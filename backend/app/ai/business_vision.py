"""企业后台视觉任务入口。

This module is deliberately narrower than the conversational AI API.  It accepts
only local image bytes, resolves a model by its database id, and delegates the
actual request to the shared gateway so quota, rate limiting, billing and audit
remain consistent with other tenant AI calls.
"""

from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.ai.adapters.openai_compatible.capabilities import OpenAIProtocolCapabilities
from app.ai.business_vision_policy import (
    VISION_DEEP_THINKING,
    authorized_model,
    ready_model,
    supports_deep_thinking,
    valid_answer,
    vision_key,
)
from app.ai.exceptions import BusinessVisionInvalidResponse
from app.ai.gateway import AIGateway
from app.ai.types import ChatMessage, ChatResponse
from app.core.data_permission import data_permission_ctx
from app.core.i18n import _
from app.core.logging import LogManager
from app.core.security import TOKEN_SCOPE_TENANT_ADMIN
from app.enums.ai import CallTypeEnum
from app.exceptions import AuthorizationException, BusinessException, NotFoundException
from app.models.tenant import Tenant, TenantAdmin
from app.repositories.ai import AIModelRepository, ProviderApiKeyRepository
from app.services.tenant.quota_service import QuotaService

logger = LogManager.get_logger("ai.business_vision")

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_WIDTH = 4096
MAX_IMAGE_HEIGHT = 4096
MAX_PROMPT_LENGTH = 4000
MAX_OUTPUT_TOKENS = 16384
_MIME_TO_FORMAT = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}


@dataclass(frozen=True)
class VisionModelOption:
    """Safe model option returned by the business preflight."""

    id: int
    code: str
    name: str
    provider_code: str
    provider_name: str
    available: bool = True
    supports_deep_thinking: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "provider_code": self.provider_code,
            "provider_name": self.provider_name,
            "available": self.available,
            "supports_deep_thinking": self.supports_deep_thinking,
        }


class BusinessVisionService:
    """Run one non conversational, tenant scoped visual analysis."""

    def __init__(self, db: AsyncSession, tenant_id: int):
        if (
            not isinstance(tenant_id, int)
            or isinstance(tenant_id, bool)
            or tenant_id <= 0
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        self.db = db
        self.tenant_id = tenant_id
        self.model_repo = AIModelRepository(db)
        self.api_key_repo = ProviderApiKeyRepository(db)
        self.gateway = AIGateway(db)

    @asynccontextmanager
    async def _isolated_service(self) -> AsyncIterator[BusinessVisionService]:
        # AIGateway commits usage. Use a fresh transaction on the same engine,
        # even when the caller has bound its session to an open connection.
        bind = self.db.bind
        if bind is None:
            raise BusinessException(
                message=_("ai.error.business_vision.not_configured")
            )
        engine = bind.engine if isinstance(bind, AsyncConnection) else bind
        async with AsyncSession(
            engine, autoflush=False, expire_on_commit=False
        ) as session:
            yield BusinessVisionService(session, self.tenant_id)

    async def analyze(
        self,
        *,
        model_id: int,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        max_tokens: int = 256,
        job_id: int | None = None,
        trigger: str | None = None,
        deep_thinking: bool = False,
    ) -> ChatResponse:
        """Analyze a local thumbnail with an authorized visual chat model."""
        self._validate_deep_thinking(deep_thinking)
        self._validate_job_context(job_id, trigger)
        token = VISION_DEEP_THINKING.set(deep_thinking)
        try:
            async with self._isolated_service() as service:
                return await service._analyze(
                    model_id,
                    image_bytes,
                    mime_type,
                    prompt,
                    max_tokens,
                    job_id=job_id,
                    trigger=trigger,
                    deep_thinking=deep_thinking,
                )
        finally:
            VISION_DEEP_THINKING.reset(token)

    async def _analyze(
        self,
        model_id: int,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        max_tokens: int,
        *,
        job_id: int | None = None,
        trigger: str | None = None,
        deep_thinking: bool = False,
    ) -> ChatResponse:
        self._validate_deep_thinking(deep_thinking)
        await self._ensure_tenant_eligible()
        identity = await self._resolve_verified_identity()
        if job_id is not None and identity is None:
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        if not isinstance(model_id, int) or isinstance(model_id, bool) or model_id <= 0:
            raise NotFoundException(
                message=_("ai.error.business_vision.model_unavailable")
            )
        clean_prompt = self._validate_prompt(prompt)
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool):
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_max_tokens")
            )
        if max_tokens < 1 or max_tokens > MAX_OUTPUT_TOKENS:
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_max_tokens")
            )

        model = await self.model_repo.get_ready_chat_with_active_provider(model_id)
        if not model or model.id != model_id or not ready_model(model, model.provider):
            raise NotFoundException(
                message=_("ai.error.business_vision.model_unavailable")
            )
        if not authorized_model(model, self.tenant_id):
            raise AuthorizationException(
                message=_("ai.error.business_vision.model_unauthorized")
            )
        provider = model.provider
        if deep_thinking and not self._supports_deep_thinking(model, provider):
            raise BusinessException(
                message=_("ai.error.business_vision.model_unavailable")
            )
        image_limit = min(MAX_IMAGE_BYTES, (model.max_image_size_mb or 5) * 1024 * 1024)
        clean_image, normalized_mime = await asyncio.to_thread(
            self._validate_and_strip_image, image_bytes, mime_type, image_limit
        )
        if not await vision_key(self.api_key_repo, provider.id, self.tenant_id):
            raise BusinessException(
                message=_("ai.error.business_vision.not_configured")
            )

        model_limit = getattr(model, "max_output_tokens", None)
        if model_limit is not None:
            max_tokens = min(max_tokens, int(model_limit))
            if max_tokens < 1:
                raise BusinessException(
                    message=_("ai.error.business_vision.invalid_max_tokens")
                )

        encoded = base64.b64encode(clean_image).decode("ascii")
        message = ChatMessage(
            role="user",
            content=clean_prompt,
            attachments=[
                {
                    "type": "image",
                    "url": f"data:{normalized_mime};base64,{encoded}",
                    "mime_type": normalized_mime,
                    "name": "business-vision-image",
                }
            ],
        )
        response = await self.gateway.chat(
            provider_code=provider.code,
            messages=[message],
            model=model.code,
            temperature=0,
            max_tokens=max_tokens,
            stream=False,
            tools=None,
            tool_choice=None,
            tenant_id=self.tenant_id,
            user_id=identity,
            user_type=TOKEN_SCOPE_TENANT_ADMIN if identity else None,
            call_type=CallTypeEnum.INTERNAL_TOOL.value,
            cache_enabled=False,
            allow_failover=False,
            redact_call_content=True,
            call_log_metadata={
                "task": "business_vision",
                "model_id": model.id,
                "provider_id": provider.id,
                "image_mime": normalized_mime,
                "image_bytes": len(clean_image),
                "prompt_chars": len(clean_prompt),
                "max_tokens": max_tokens,
                **(
                    {"job_id": job_id, "trigger": trigger} if job_id is not None else {}
                ),
            },
        )

        if not valid_answer(response):
            raise BusinessVisionInvalidResponse()
        return ChatResponse(
            message=ChatMessage(role="assistant", content=response.message.content),
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            total_tokens=response.total_tokens,
            cost=response.cost,
            model=model.code,
        )

    @staticmethod
    def _validate_job_context(job_id: int | None, trigger: str | None) -> None:
        """Validate the optional scheduled-job identity as one atomic pair."""
        if job_id is None and trigger is None:
            return
        if (
            type(job_id) is not int
            or job_id <= 0
            or trigger not in ("manual", "automatic")
        ):
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_job_context")
            )

    async def _resolve_verified_identity(self) -> int | None:
        """Resolve only an active tenant administrator from the trusted request context."""
        context = data_permission_ctx.get()
        if not isinstance(context, dict):
            return None
        current_tenant_id = context.get("current_tenant_id")
        current_user_id = context.get("current_user_id")
        if current_tenant_id is None:
            # Platform administrators and legacy workers have no tenant identity;
            # they may keep using the system call path without being attributed.
            return None
        if current_tenant_id != self.tenant_id:
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        if context.get("current_user_scope") != TOKEN_SCOPE_TENANT_ADMIN:
            return None
        if (
            type(current_tenant_id) is not int
            or type(current_user_id) is not int
            or current_user_id <= 0
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        admin = await self.db.get(TenantAdmin, current_user_id)
        if (
            admin is None
            or type(getattr(admin, "id", None)) is not int
            or admin.id != current_user_id
            or type(getattr(admin, "tenant_id", None)) is not int
            or admin.tenant_id != self.tenant_id
            or not getattr(admin, "is_active", False)
            or getattr(admin, "is_deleted", True)
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        return current_user_id

    async def list_authorized_vision_models(self) -> list[dict[str, Any]]:
        """Return visual models that this tenant can actually call."""
        if self.db.in_transaction():
            # Reuse the caller's checked-out connection with a separate identity map.
            # This read-only scope neither flushes local edits nor owns the transaction.
            async with AsyncSession(
                bind=await self.db.connection(),
                autoflush=False,
                join_transaction_mode="rollback_only",
            ) as reader:
                return await BusinessVisionService(
                    reader, self.tenant_id
                )._list_models()
        async with self._isolated_service() as service:
            return await service._list_models()

    async def _list_models(self) -> list[dict[str, Any]]:
        await self._ensure_tenant_eligible()
        models = await self.model_repo.list_ready_vision_models()
        options: list[dict[str, Any]] = []
        availability: dict[int, bool] = {}
        for model in models:
            provider = getattr(model, "provider", None)
            if not ready_model(model, provider) or not authorized_model(
                model, self.tenant_id
            ):
                continue
            if provider.id not in availability:
                availability[provider.id] = bool(
                    await vision_key(self.api_key_repo, provider.id, self.tenant_id)
                )
            if availability[provider.id]:
                options.append(
                    VisionModelOption(
                        id=model.id,
                        code=model.code,
                        name=model.name,
                        provider_code=provider.code,
                        provider_name=getattr(provider, "name", provider.code),
                        supports_deep_thinking=self._supports_deep_thinking(
                            model, provider
                        ),
                    ).as_dict()
                )
        return options

    async def get_vision_model_options(self) -> dict[str, Any]:
        """Return preflight data with an explicit unavailable reason."""
        options = await self.list_authorized_vision_models()
        return {
            "available": bool(options),
            "models": options,
            "reason": None if options else "no_authorized_vision_model",
        }

    async def _ensure_tenant_eligible(self) -> None:
        current = (data_permission_ctx.get() or {}).get("current_tenant_id")
        if current is not None and (
            type(current) is not int or current != self.tenant_id
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_required")
            )
        tenant = await self.db.get(Tenant, self.tenant_id)
        if (
            tenant is None
            or not tenant.is_active
            or tenant.is_deleted
            or tenant.id != self.tenant_id
            or (
                tenant.expires_at is not None
                and (
                    tenant.expires_at.tzinfo is None
                    or tenant.expires_at <= datetime.now(UTC)
                )
            )
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_unavailable")
            )
        plan = tenant.tenant_plan
        if (
            plan is None
            or not tenant.plan_id
            or tenant.plan_id != plan.id
            or plan.is_deleted
            or not plan.is_active
            or not self._valid_features(tenant.quota)
            or not self._valid_features(plan.features)
            or QuotaService(self.db, tenant).get_feature("ai_enabled", True) is not True
        ):
            raise AuthorizationException(
                message=_("ai.error.business_vision.tenant_ai_disabled")
            )

    @staticmethod
    def _validate_deep_thinking(value: bool) -> None:
        if type(value) is not bool:
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_deep_thinking")
            )

    @staticmethod
    def _provider_wire_api(provider: Any) -> str | None:
        try:
            capabilities = OpenAIProtocolCapabilities.from_provider_config(
                provider_config=(
                    provider.config if isinstance(provider.config, dict) else {}
                ),
                configured_wire_api=None,
            )
        except Exception:
            return None
        return capabilities.primary_wire_api

    @classmethod
    def _supports_deep_thinking(cls, model: Any, provider: Any) -> bool:
        return supports_deep_thinking(
            model=str(getattr(model, "code", "")),
            base_url=getattr(provider, "base_url", None),
            wire_api=cls._provider_wire_api(provider),
        )

    @staticmethod
    def _valid_features(values: Any) -> bool:
        return values is None or (
            isinstance(values, dict)
            and ("ai_enabled" not in values or isinstance(values["ai_enabled"], bool))
        )

    @staticmethod
    def _validate_prompt(prompt: str) -> str:
        if not isinstance(prompt, str):
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_prompt")
            )
        value = prompt.strip()
        if (
            not value
            or len(value) > MAX_PROMPT_LENGTH
            or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
        ):
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_prompt")
            )
        return value

    @staticmethod
    def _validate_and_strip_image(
        image_bytes: bytes, mime_type: str, limit: int = MAX_IMAGE_BYTES
    ) -> tuple[bytes, str]:
        if not isinstance(image_bytes, (bytes, bytearray, memoryview)):
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        if not image_bytes or memoryview(image_bytes).nbytes > limit:
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        raw = bytes(image_bytes)
        mime = mime_type.strip().lower() if isinstance(mime_type, str) else ""
        expected_format = _MIME_TO_FORMAT.get(mime)
        if expected_format is None:
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_image_type")
            )
        try:
            formats = tuple(_MIME_TO_FORMAT.values())
            with Image.open(io.BytesIO(raw), formats=formats) as source:
                if source.format != expected_format:
                    raise BusinessException(
                        message=_("ai.error.business_vision.invalid_image_type")
                    )
                width, height = source.size
                if (
                    width < 1
                    or height < 1
                    or width > MAX_IMAGE_WIDTH
                    or height > MAX_IMAGE_HEIGHT
                ):
                    raise BusinessException(
                        message=_("ai.error.business_vision.image_dimensions_exceeded")
                    )
                if getattr(source, "n_frames", 1) != 1:
                    raise BusinessException(
                        message=_("ai.error.business_vision.invalid_image")
                    )
                source.verify()
            with Image.open(io.BytesIO(raw), formats=[expected_format]) as source:
                image = ImageOps.exif_transpose(source).convert(
                    "RGB" if expected_format == "JPEG" else "RGBA"
                )
                image.info.clear()
                output = io.BytesIO()
                save_options: dict[str, Any] = {"format": expected_format}
                if expected_format == "JPEG":
                    save_options.update({"quality": 90, "optimize": True})
                elif expected_format == "PNG":
                    save_options.update({"optimize": True})
                elif expected_format == "WEBP":
                    save_options.update({"quality": 90, "method": 4})
                image.save(output, exif=b"", **save_options)
                cleaned = output.getvalue()
        except BusinessException:
            raise
        except Exception as exc:
            logger.info("Business vision image rejected: type={}", type(exc).__name__)
            raise BusinessException(
                message=_("ai.error.business_vision.invalid_image")
            ) from None
        if not cleaned or len(cleaned) > limit:
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        return cleaned, mime


__all__ = [
    "BusinessVisionService",
    "VisionModelOption",
    "MAX_IMAGE_BYTES",
    "MAX_IMAGE_WIDTH",
    "MAX_IMAGE_HEIGHT",
]
