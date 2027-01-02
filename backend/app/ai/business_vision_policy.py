"""Shared preflight and execution guards for internal vision tasks."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from app.ai.exceptions import ProviderError
from app.ai.types import ChatMessage, ChatResponse
from app.enums.ai import CallTypeEnum
from app.enums.common import ResourceScopeEnum

_QWEN_VISION_THINKING_MODEL = re.compile(
    r"(?:qwen3\.5-flash(?:-\d{4}-\d{2}-\d{2})?|"
    r"qwen3\.7-plus(?:-2026-05-26)?|qwen4-max)\Z"
)
_DASHSCOPE_WORKSPACE_HOST = re.compile(
    r"llm-[a-z0-9-]+\.[a-z0-9-]+\.maas\.aliyuncs\.com\Z"
)
_VOLCENGINE_VISION_THINKING_MODEL = "doubao-seed-2-1-lite-260915"
_VOLCENGINE_VISION_THINKING_MODELS = frozenset(
    {
        _VOLCENGINE_VISION_THINKING_MODEL,
        "doubao-seed-2-2-turbo-261215",
        "deepseek-v4-1-flash-260910",
        "deepseek-v4-1-flash-261017",
        "deepseek-v4-1-flash-economy-261017",
    }
)

# This value is deliberately scoped to one task context.  It must never be
# copied into adapter kwargs or provider/model configuration.
VISION_DEEP_THINKING: ContextVar[bool | None] = ContextVar(
    "business_vision_deep_thinking", default=None
)


def _is_dashscope_vision_thinking_model(model: str, base_url: Any) -> bool:
    """Match the exact Qwen models and official DashScope endpoints."""
    if not isinstance(model, str) or not _QWEN_VISION_THINKING_MODEL.fullmatch(model):
        return False
    if model.startswith("qwen3.5-flash-"):
        try:
            date.fromisoformat(model.removeprefix("qwen3.5-flash-"))
        except ValueError:
            return False
    try:
        parsed = urlsplit(str(base_url or ""))
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("/compatible-mode/v1", "/compatible-mode/v1/")
    ):
        return False
    host = (parsed.hostname or "").lower()
    return host == "dashscope.aliyuncs.com" or bool(
        _DASHSCOPE_WORKSPACE_HOST.fullmatch(host)
    )


def _is_volcengine_vision_thinking_model(model: str, base_url: Any) -> bool:
    """Match exact supported models and the official Volcengine Ark endpoint."""
    if model not in _VOLCENGINE_VISION_THINKING_MODELS:
        return False
    try:
        parsed = urlsplit(str(base_url or ""))
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == "ark.cn-beijing.volces.com"
        and parsed.username is None
        and parsed.password is None
        and port is None
        and not parsed.query
        and not parsed.fragment
        and parsed.path in ("/api/v3", "/api/v3/")
    )


def supports_deep_thinking(*, model: str, base_url: Any, wire_api: str | None) -> bool:
    """Return whether a model/provider pair supports explicit vision thinking."""
    if wire_api != "chat_completions":
        return False
    return _is_dashscope_vision_thinking_model(
        model, base_url
    ) or _is_volcengine_vision_thinking_model(model, base_url)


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
        ):
            value = metadata.get(field)
            if type(value) is int and value > 0:
                data[field] = value
        mime = metadata.get("image_mime")
        if mime in ("image/jpeg", "image/png", "image/webp"):
            data["image_mime"] = mime
        trigger = metadata.get("trigger")
        job_id = metadata.get("job_id")
        if type(job_id) is int and job_id > 0 and trigger in ("manual", "automatic"):
            data.update(job_id=job_id, trigger=trigger)
    return data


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
