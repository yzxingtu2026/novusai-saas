"""Shared preflight and execution guards for internal vision tasks."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app.ai.exceptions import ProviderError
from app.ai.types import ChatMessage, ChatResponse
from app.enums.ai import CallTypeEnum
from app.enums.common import ResourceScopeEnum


def authorized_model(model: Any, tenant_id: int) -> bool:
    config = model.config
    if config is None:
        return True
    if not isinstance(config, dict):
        return False
    # Treat malformed or contradictory restrictions as a denial, never as absent.
    restrictions: set[int] | None = None
    for name in ("authorized_tenant_ids", "tenant_ids"):
        if name not in config:
            continue
        values = config[name]
        if not isinstance(values, list) or any(
            type(v) is not int or v <= 0 for v in values
        ):
            return False
        allowed = set(values)
        if tenant_id not in allowed or (
            restrictions is not None and allowed != restrictions
        ):
            return False
        restrictions = allowed
    return True


def ready_model(model: Any, provider: Any) -> bool:
    return bool(
        model
        and provider
        and model.is_active
        and not model.is_deleted
        and model.type == "chat"
        and model.supports_vision
        and model.provider_id == provider.id
        and provider.is_active
        and not provider.is_deleted
        and provider.type == "openai_compatible"
        and all(
            v is None or (type(v) is int and v > 0)
            for v in (
                model.max_output_tokens,
                model.max_image_count,
                model.max_image_size_mb,
            )
        )
    )


def usable_key(key: Any, provider_id: int, tenant_id: int) -> bool:
    return bool(
        key
        and key.provider_id == provider_id
        and key.is_active
        and not key.is_deleted
        and (
            (
                key.owner_tenant_id == tenant_id
                and key.scope == ResourceScopeEnum.SELECTED_TENANTS.value
            )
            or (
                key.owner_tenant_id is None
                and key.scope == ResourceScopeEnum.GLOBAL_SHARED.value
            )
        )
        and key.is_available()
    )


async def vision_key(repo: Any, provider_id: int, tenant_id: int) -> Any:
    # Unlike a single-row query this handles several active keys (including exhausted keys).
    keys = await repo.get_available_keys_with_load_balancing(
        provider_id=provider_id, tenant_id=tenant_id
    )
    return next((key for key in keys if usable_key(key, provider_id, tenant_id)), None)


def valid_answer(response: ChatResponse) -> bool:
    message = response.message
    if not (
        isinstance(message, ChatMessage)
        and message.role == "assistant"
        and isinstance(message.content, str)
        and message.content.strip()
        and not message.tool_calls
        and not message.tool_call_id
        and not message.attachments
        and not response.tool_calls
        and response.finish_reason in (None, "stop")
    ):
        return False
    # The Responses converter normalizes role to assistant. Verify its source as well.
    raw = response.raw_response
    if isinstance(raw, dict) and "choices" in raw:
        choices = raw["choices"]
        if (
            not isinstance(choices, list)
            or len(choices) != 1
            or not isinstance(choices[0], dict)
        ):
            return False
        original = choices[0].get("message")
        if not isinstance(original, dict) or original.get("role") != "assistant":
            return False
        if any(
            original.get(name)
            for name in ("function_call", "tool_calls", "audio", "refusal")
        ):
            return False
    if isinstance(raw, dict) and "output" in raw:
        output = raw["output"]
        if not isinstance(output, list):
            return False
        seen_message = False
        for item in output:
            if not isinstance(item, dict):
                return False
            if item.get("type") == "reasoning":
                continue
            parts = item.get("content")
            if (
                item.get("type") != "message"
                or item.get("role") != "assistant"
                or item.get("status") not in (None, "completed")
                or not isinstance(parts, list)
                or any(
                    not isinstance(part, dict) or part.get("type") != "output_text"
                    for part in parts
                )
            ):
                return False
            seen_message = True
        return seen_message
    return True


def vision_log_data(metadata: dict[str, Any] | None) -> dict[str, Any]:
    # Build a new object before the queue boundary. Never merge a caller dict.
    data = {
        "internal": True,
        "call_type": CallTypeEnum.INTERNAL_TOOL.value,
        "task": "business_vision",
    }
    if isinstance(metadata, dict):
        for field in (
            "provider_id",
            "model_id",
            "image_bytes",
            "prompt_chars",
            "max_tokens",
            "job_id",
            "interrupted",
        ):
            value = metadata.get(field)
            if field == "interrupted":
                if value is True:
                    data[field] = True
                continue
            if type(value) is int and value > 0:
                data[field] = value
        mime = metadata.get("image_mime")
        if mime in ("image/jpeg", "image/png", "image/webp"):
            data["image_mime"] = mime
        trigger = metadata.get("trigger")
        if trigger in ("manual", "automatic"):
            data["trigger"] = trigger
            data["initiator"] = (
                "system_automatic" if trigger == "automatic" else "tenant_admin"
            )
    return data


def is_business_vision_log_metadata(metadata: Any) -> bool:
    """Recognize redacted visual logs, including records written before this fix."""
    if not isinstance(metadata, dict):
        return False
    request = metadata.get("request")
    if not isinstance(request, dict):
        request = metadata
    return bool(
        request.get("task") == "business_vision"
        and request.get("internal") is True
        and request.get("call_type") == CallTypeEnum.INTERNAL_TOOL.value
    )


def image_url(messages: list[ChatMessage]) -> str:
    if len(messages) != 1 or messages[0].role != "user":
        raise ProviderError()
    attachments = messages[0].attachments or []
    if len(attachments) != 1 or attachments[0].get("type") != "image":
        raise ProviderError()
    image = attachments[0]
    mime = image.get("mime_type")
    url = image.get("url")
    if (
        mime not in ("image/jpeg", "image/png", "image/webp")
        or not isinstance(url, str)
        or not url.startswith(f"data:{mime};base64,")
        or image.get("attachment_id") is not None
        or image.get("id") is not None
    ):
        raise ProviderError()
    return url


def validate_wire_image(
    params: dict[str, Any], messages: list[ChatMessage], *, responses: bool
) -> None:
    """Refuse a missing/replaced image before either SDK entry point can send."""
    expected = image_url(messages)
    inputs = params.get("input" if responses else "messages")
    if (
        not isinstance(inputs, list)
        or len(inputs) != 1
        or inputs[0].get("role") != "user"
        or params.get("tools")
        or params.get("tool_choice")
        or params.get("stream")
    ):
        raise ProviderError()
    parts = inputs[0].get("content")
    if not isinstance(parts, list) or len(parts) != 2:
        raise ProviderError()
    text, image = parts
    if (
        text.get("type") != ("input_text" if responses else "text")
        or text.get("text") != messages[0].content
    ):
        raise ProviderError()
    if image.get("type") != ("input_image" if responses else "image_url"):
        raise ProviderError()
    url = image.get("image_url")
    if not responses:
        url = url.get("url") if isinstance(url, dict) else None
    if url != expected:
        raise ProviderError()


@contextmanager
def private_sdk_logging() -> Iterator[None]:
    """Drop request dumps from the SDK for this call, not concurrent users."""
    private = ContextVar("private_vision_request", default=False)
    token = private.set(True)

    def allowed(_record: logging.LogRecord) -> bool:
        return not private.get()

    loggers = [
        logging.getLogger(name)
        for name in ("openai._base_client", "openai._response", "httpx")
    ]
    for logger in loggers:
        logger.addFilter(allowed)
    try:
        yield
    finally:
        private.reset(token)
        for logger in loggers:
            logger.removeFilter(allowed)
