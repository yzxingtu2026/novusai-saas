"""企业后台视觉任务入口。

This module is deliberately narrower than the conversational AI API.  It accepts
only local image bytes, resolves a model by its database id, and delegates the
actual request to the shared gateway so quota, rate limiting, billing and audit
remain consistent with other tenant AI calls.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import AIGateway
from app.ai.types import ChatMessage, ChatResponse
from app.core.i18n import _
from app.core.logging import LogManager
from app.enums.ai import CallTypeEnum
from app.exceptions import AuthorizationException, BusinessException, NotFoundException
from app.models.tenant import Tenant, TenantPlan
from app.repositories.ai import AIModelRepository, ProviderApiKeyRepository

logger = LogManager.get_logger("ai.business_vision")

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_WIDTH = 4096
MAX_IMAGE_HEIGHT = 4096
MAX_PROMPT_LENGTH = 4000
MAX_OUTPUT_TOKENS = 4096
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

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "provider_code": self.provider_code,
            "provider_name": self.provider_name,
            "available": self.available,
        }


class BusinessVisionService:
    """Run one non conversational, tenant scoped visual analysis."""

    def __init__(self, db: AsyncSession, tenant_id: int):
        if (
            not isinstance(tenant_id, int)
            or isinstance(tenant_id, bool)
            or tenant_id <= 0
        ):
            raise AuthorizationException(message=_("ai.error.business_vision.tenant_required"))
        self.db = db
        self.tenant_id = tenant_id
        self.model_repo = AIModelRepository(db)
        self.api_key_repo = ProviderApiKeyRepository(db)
        self.gateway = AIGateway(db)

    async def analyze(
        self,
        *,
        model_id: int,
        image_bytes: bytes,
        mime_type: str,
        prompt: str,
        max_tokens: int = 256,
    ) -> ChatResponse:
        """Analyze a local thumbnail with an authorized visual chat model."""
        await self._ensure_tenant_eligible()
        if not isinstance(model_id, int) or isinstance(model_id, bool) or model_id <= 0:
            raise NotFoundException(message=_("ai.error.business_vision.model_unavailable"))
        clean_image, normalized_mime = self._validate_and_strip_image(
            image_bytes, mime_type
        )
        clean_prompt = self._validate_prompt(prompt)
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool):
            raise BusinessException(message=_("ai.error.business_vision.invalid_max_tokens"))
        if max_tokens < 1 or max_tokens > MAX_OUTPUT_TOKENS:
            raise BusinessException(message=_("ai.error.business_vision.invalid_max_tokens"))

        model = await self.model_repo.get_ready_chat_with_active_provider(model_id)
        if not model or not getattr(model, "supports_vision", False):
            raise NotFoundException(message=_("ai.error.business_vision.model_unavailable"))
        self._ensure_model_authorized(model)
        provider = model.provider
        if (
            not provider
            or not getattr(provider, "is_active", False)
            or getattr(provider, "is_deleted", False)
        ):
            raise NotFoundException(message=_("ai.error.business_vision.provider_unavailable"))
        api_key = await self.api_key_repo.get_available_key(
            provider_id=provider.id,
            tenant_id=self.tenant_id,
        )
        if not api_key:
            raise BusinessException(message=_("ai.error.business_vision.not_configured"))

        model_limit = getattr(model, "max_output_tokens", None)
        if model_limit is not None:
            max_tokens = min(max_tokens, int(model_limit))
            if max_tokens < 1:
                raise BusinessException(message=_("ai.error.business_vision.invalid_max_tokens"))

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
        return await self.gateway.chat(
            provider_code=provider.code,
            messages=[message],
            model=model.code,
            temperature=0,
            max_tokens=max_tokens,
            stream=False,
            tools=None,
            tool_choice=None,
            tenant_id=self.tenant_id,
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
            },
        )

    async def list_authorized_vision_models(self) -> list[dict[str, Any]]:
        """Return visual models that this tenant can actually call."""
        await self._ensure_tenant_eligible()
        models = await self.model_repo.list_ready_vision_models()
        options: list[dict[str, Any]] = []
        for model in models:
            provider = getattr(model, "provider", None)
            if not provider or not self._model_is_authorized(model, self.tenant_id):
                continue
            key = await self.api_key_repo.get_available_key(
                provider_id=provider.id,
                tenant_id=self.tenant_id,
            )
            if key:
                options.append(
                    VisionModelOption(
                        id=model.id,
                        code=model.code,
                        name=model.name,
                        provider_code=provider.code,
                        provider_name=getattr(provider, "name", provider.code),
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

    # Aliases keep the preflight vocabulary convenient for callers.
    get_authorized_vision_models = list_authorized_vision_models
    list_available_vision_models = list_authorized_vision_models
    list_vision_models = list_authorized_vision_models
    get_available_vision_models = list_authorized_vision_models

    async def _ensure_tenant_eligible(self) -> None:
        tenant = await self.db.get(Tenant, self.tenant_id)
        if (
            tenant is None
            or getattr(tenant, "is_deleted", False)
            or not getattr(tenant, "is_active", False)
        ):
            raise AuthorizationException(message=_("ai.error.business_vision.tenant_unavailable"))
        plan = getattr(tenant, "tenant_plan", None)
        plan_id = getattr(tenant, "plan_id", None)
        if plan is None and plan_id is not None:
            plan = await self.db.get(TenantPlan, plan_id)
        if (
            plan is None
            or getattr(plan, "is_deleted", False)
            or not getattr(plan, "is_active", False)
            or not self._plan_allows_ai(plan)
        ):
            raise AuthorizationException(message=_("ai.error.business_vision.tenant_ai_disabled"))

    @staticmethod
    def _plan_allows_ai(plan: Any) -> bool:
        getter = getattr(plan, "get_feature", None)
        if callable(getter):
            return bool(getter("ai_enabled", True))
        features = getattr(plan, "features", None)
        return bool(features.get("ai_enabled", True)) if isinstance(features, dict) else True

    @staticmethod
    def _model_is_authorized(model: Any, tenant_id: int | None = None) -> bool:
        config = getattr(model, "config", None)
        if not isinstance(config, dict):
            return True
        allowed = config.get("authorized_tenant_ids", config.get("tenant_ids"))
        if allowed is None:
            return True
        try:
            return tenant_id in {int(value) for value in allowed}
        except (TypeError, ValueError):
            return False

    def _ensure_model_authorized(self, model: Any) -> None:
        if not self._model_is_authorized(model, self.tenant_id):
            raise AuthorizationException(message=_("ai.error.business_vision.model_unauthorized"))

    @staticmethod
    def _validate_prompt(prompt: str) -> str:
        if not isinstance(prompt, str):
            raise BusinessException(message=_("ai.error.business_vision.invalid_prompt"))
        value = prompt.strip()
        if not value or len(value) > MAX_PROMPT_LENGTH:
            raise BusinessException(message=_("ai.error.business_vision.invalid_prompt"))
        return value

    @staticmethod
    def _validate_and_strip_image(image_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
        if not isinstance(image_bytes, (bytes, bytearray, memoryview)):
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        raw = bytes(image_bytes)
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        mime = str(mime_type or "").split(";", 1)[0].strip().lower()
        expected_format = _MIME_TO_FORMAT.get(mime)
        if expected_format is None:
            raise BusinessException(message=_("ai.error.business_vision.invalid_image_type"))
        try:
            with Image.open(io.BytesIO(raw)) as source:
                source.verify()
            with Image.open(io.BytesIO(raw)) as source:
                if source.format != expected_format:
                    raise BusinessException(message=_("ai.error.business_vision.invalid_image_type"))
                width, height = source.size
                if (
                    width < 1
                    or height < 1
                    or width > MAX_IMAGE_WIDTH
                    or height > MAX_IMAGE_HEIGHT
                ):
                    raise BusinessException(message=_("ai.error.business_vision.image_dimensions_exceeded"))
                image = ImageOps.exif_transpose(source).copy()
                image.info.clear()
                if expected_format == "JPEG":
                    image = image.convert("RGB")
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
            raise BusinessException(message=_("ai.error.business_vision.invalid_image")) from None
        if not cleaned or len(cleaned) > MAX_IMAGE_BYTES:
            raise BusinessException(message=_("ai.error.business_vision.invalid_image"))
        return cleaned, mime


__all__ = [
    "BusinessVisionService",
    "VisionModelOption",
    "MAX_IMAGE_BYTES",
    "MAX_IMAGE_WIDTH",
    "MAX_IMAGE_HEIGHT",
]
