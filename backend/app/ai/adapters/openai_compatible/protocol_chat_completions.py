"""chat.completions protocol helpers for OpenAI-compatible adapters."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from typing import Any, Protocol
from urllib.parse import urlsplit

from openai import APIError

from app.ai.adapters.openai_compatible.support.client_options import (
    with_client_retry_override,
)
from app.ai.adapters.openai_compatible.support.protocol_chat_completions_helpers import (
    build_chat_completion_error,
    convert_chat_chunk,
    convert_chat_response,
)
from app.ai.exceptions import ProviderError
from app.ai.types import ChatChunk, ChatMessage, ChatResponse
from app.core.i18n import _
from app.core.logging import LogManager

logger = LogManager.get_logger("ai")

_QWEN_VISION_THINKING_MODEL = re.compile(
    r"(?:qwen3\.5-flash(?:-\d{4}-\d{2}-\d{2})?|"
    r"qwen3\.7-plus(?:-2026-05-26)?|qwen4-max)\Z"
)
_DASHSCOPE_WORKSPACE_HOST = re.compile(
    r"llm-[a-z0-9-]+\.[a-z0-9-]+\.maas\.aliyuncs\.com\Z"
)
_VOLCENGINE_VISION_THINKING_MODEL = "doubao-seed-2-1-lite-260915"


def _is_dashscope_vision_thinking_model(model: str, base_url: Any) -> bool:
    """Match supported Qwen vision models and official DashScope URLs."""
    if not _QWEN_VISION_THINKING_MODEL.fullmatch(model):
        return False
    if model.startswith("qwen3.5-flash-"):
        try:
            date.fromisoformat(model.removeprefix("qwen3.5-flash-"))
        except ValueError:
            return False
    try:
        parsed = urlsplit(str(base_url or ""))
        # Accessing port also validates malformed/out-of-range port syntax.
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
    """Match the supported Seed model and official Volcengine Ark endpoint."""
    if model != _VOLCENGINE_VISION_THINKING_MODEL:
        return False
    try:
        parsed = urlsplit(str(base_url or ""))
        # Accessing port also validates malformed/out-of-range port syntax.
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


class ChatCompletionsAdapterProtocol(Protocol):
    client: Any

    def _log_upstream_request(
        self,
        *,
        endpoint_path: str,
        model: str,
        stream: bool,
        wire_api: str | None = None,
    ) -> None: ...

    def _extract_usage_tokens(
        self,
        usage: Any,
    ) -> tuple[int | None, int | None, int | None]: ...

    async def _next_stream_event_with_timeout(
        self,
        stream: Any,
        *,
        timeout_seconds: float | None,
        model: str,
        wire_api: str,
    ) -> Any: ...


async def execute_chat_via_chat_completions(
    *,
    adapter: ChatCompletionsAdapterProtocol,
    request_params: dict[str, Any],
    messages: list[ChatMessage],
    model: str,
) -> ChatResponse:
    request_params = dict(request_params)
    client_max_retries = request_params.pop("_client_max_retries", None)
    effective_model = str(request_params.get("model") or model)
    if getattr(adapter, "config", {}).get("internal_redact_content"):
        from app.ai.business_vision_policy import validate_wire_image

        validate_wire_image(request_params, messages, responses=False)
        client_max_retries = 0
        # Keep final wire fields server-controlled even on non-DashScope endpoints.
        request_params.pop("extra_body", None)
        base_url = getattr(
            adapter, "base_url", getattr(adapter.client, "base_url", None)
        )
        if _is_volcengine_vision_thinking_model(effective_model, base_url):
            request_params["extra_body"] = {"thinking": {"type": "disabled"}}
        elif _is_dashscope_vision_thinking_model(effective_model, base_url):
            # Caller/provider extras cannot override this server-controlled policy.
            request_params["extra_body"] = {"enable_thinking": False}
    else:
        adapter._log_upstream_request(
            endpoint_path="chat/completions",
            model=effective_model,
            stream=False,
            wire_api="chat_completions",
        )
    logger.info("Chat request: model={} messages={}", effective_model, len(messages))

    client = with_client_retry_override(
        adapter.client,
        max_retries=client_max_retries,
    )
    raw_response = await client.chat.completions.with_raw_response.create(
        **request_params
    )
    response = raw_response.parse()

    if isinstance(response, str):
        logger.error(
            "Chat response returned invalid string payload: model={} status_code={}",
            model,
            raw_response.status_code,
        )
        raise ProviderError(
            _("ai.request_failed"),
            provider_code="openai",
            model_code=model,
            upstream_status_code=raw_response.status_code,
        )

    return convert_chat_response(
        adapter=adapter,
        response=response,
        model=model,
        upstream_status_code=raw_response.status_code,
    )


async def execute_stream_chat_via_chat_completions(
    *,
    adapter: ChatCompletionsAdapterProtocol,
    request_params: dict[str, Any],
    model: str,
    aclose_stream: Callable[[Any], Awaitable[None]],
    normalize_timeout: Callable[[Any], float | None],
) -> AsyncIterator[ChatChunk]:
    request_params = dict(request_params)
    client_max_retries = request_params.pop("_client_max_retries", None)
    effective_model = str(request_params.get("model") or model)
    adapter._log_upstream_request(
        endpoint_path="chat/completions",
        model=effective_model,
        stream=True,
        wire_api="chat_completions",
    )
    logger.info("Stream chat request: model={}", effective_model)

    client = with_client_retry_override(
        adapter.client,
        max_retries=client_max_retries,
    )
    stream = await client.chat.completions.create(**request_params)
    stream_iter = aiter(stream)
    stream_timeout_seconds = normalize_timeout(request_params.get("timeout"))
    upstream_status_code = getattr(
        getattr(stream, "response", None), "status_code", 200
    )

    try:
        while True:
            try:
                chunk = await adapter._next_stream_event_with_timeout(
                    stream_iter,
                    timeout_seconds=stream_timeout_seconds,
                    model=effective_model,
                    wire_api="chat_completions",
                )
            except StopAsyncIteration:
                return

            chat_chunk = convert_chat_chunk(
                adapter=adapter,
                chunk=chunk,
                model=model,
                upstream_status_code=upstream_status_code,
            )
            yield chat_chunk
            if chat_chunk.finish_reason is not None:
                logger.info(
                    "Stream finish_reason received, closing upstream: model={} finish_reason={} wire_api=chat_completions",
                    model,
                    chat_chunk.finish_reason,
                )
                return
    except APIError as exc:
        # The SDK raises APIError with the raw body for an SSE error envelope.
        if type(exc) is not APIError or exc.body is None:
            raise
        error = build_chat_completion_error(
            exc.body, model=model, upstream_status_code=upstream_status_code
        )
    finally:
        await aclose_stream(stream)

    # Raise outside the SDK exception handler so the provider body cannot leak via chaining.
    raise error
