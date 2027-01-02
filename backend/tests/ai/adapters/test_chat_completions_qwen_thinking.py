from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from app.ai.adapters.openai_compatible import protocol_chat_completions
from app.ai.adapters.openai_compatible.protocol_chat_completions import (
    _is_dashscope_vision_thinking_model,
    execute_chat_via_chat_completions,
)
from app.ai.business_vision_policy import supports_deep_thinking
from app.ai.types import ChatMessage

pytestmark = pytest.mark.structural


@pytest.mark.parametrize(
    ("model", "base_url", "expected"),
    [
        (
            "qwen3.5-flash",
            "https://dashscope.aliyuncs.com/compatible-mode/v1/",
            True,
        ),
        (
            "qwen3.5-flash-2026-02-23",
            "https://llm-example.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
            True,
        ),
        (
            "qwen3.7-plus",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            True,
        ),
        (
            "qwen3.7-plus-2026-05-26",
            "https://llm-example.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/",
            True,
        ),
        (
            "qwen4-max",
            "https://dashscope.aliyuncs.com/compatible-mode/v1/",
            True,
        ),
        (
            "qwen3.7-plus-latest",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.7-plus-2026-99-99",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen4-max-2026-05-26",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "prefix-qwen3.5-flash",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash-latest",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash-2026-99-99",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash",
            "http://dashscope.aliyuncs.com/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash",
            "https://dashscope.aliyuncs.com:443/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash",
            "https://dashscope.aliyuncs.com.evil.test/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash",
            "https://dashscope.aliyuncs.com/proxy/compatible-mode/v1",
            False,
        ),
        (
            "qwen3.5-flash",
            "https://dashscope.aliyuncs.com/compatible-mode/v1?x=1",
            False,
        ),
    ],
)
def test_dashscope_model_and_endpoint_are_exact(model, base_url, expected):
    assert _is_dashscope_vision_thinking_model(model, base_url) is expected


@pytest.mark.parametrize(
    ("model", "base_url", "expected"),
    [
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/api/v3",
            True,
        ),
        (
            "doubao-seed-2-2-turbo-261215",
            "https://ark.cn-beijing.volces.com/api/v3",
            True,
        ),
        (
            "deepseek-v4-1-flash-economy-261017",
            "https://ark.cn-beijing.volces.com/api/v3",
            True,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/api/v3/",
            True,
        ),
        (
            "doubao-seed-2-2-turbo-261215",
            "https://ark.cn-beijing.volces.com/api/v3/",
            True,
        ),
        (
            "doubao-seed-2-2-turbo-261215-latest",
            "https://ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915-latest",
            "https://ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "deepseek-v4-1-flash-economy-261017-latest",
            "https://ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260916",
            "https://ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "http://ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com:443/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://user@ark.cn-beijing.volces.com/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com.evil.test/api/v3",
            False,
        ),
        (
            "deepseek-v4-1-flash-economy-261017",
            "https://ark.cn-beijing.volces.com.evil.test/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/proxy/api/v3",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/api/v3/extra",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/api/v3?region=cn",
            False,
        ),
        (
            "doubao-seed-2-1-lite-260915",
            "https://ark.cn-beijing.volces.com/api/v3#fragment",
            False,
        ),
    ],
)
def test_volcengine_model_and_endpoint_are_exact(model, base_url, expected):
    is_supported = getattr(
        protocol_chat_completions,
        "_is_volcengine_vision_thinking_model",
        lambda *_: False,
    )
    assert is_supported(model, base_url) is expected


@pytest.mark.parametrize(
    "model",
    [
        "doubao-seed-2-2-turbo-261215",
        "deepseek-v4-1-flash-260910",
        "deepseek-v4-1-flash-261017",
    ],
)
@pytest.mark.parametrize(
    ("base_url", "wire_api", "expected"),
    [
        ("https://ark.cn-beijing.volces.com/api/v3", "chat_completions", True),
        ("https://ark.cn-beijing.volces.com/api/v3/", "chat_completions", True),
        ("https://ark.cn-beijing.volces.com/api/v3", "responses", False),
        ("https://other.example.test/api/v3", "chat_completions", False),
    ],
)
def test_volcengine_thinking_capability_matches_protocol_and_endpoint(
    model, base_url, wire_api, expected
):
    assert (
        supports_deep_thinking(model=model, base_url=base_url, wire_api=wire_api)
        is expected
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint", "model", "expect_disabled"),
    [
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "doubao-seed-2-1-lite-260915",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "doubao-seed-2-2-turbo-261215",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-economy-261017",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-260910",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3/",
            "deepseek-v4-1-flash-261017",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-260911",
            False,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-261017-latest",
            False,
        ),
        (
            "https://ark.cn-beijing.volces.com.example.test/api/v3",
            "deepseek-v4-1-flash-260910",
            False,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3/",
            "doubao-seed-2-1-lite-260915",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3/",
            "doubao-seed-2-2-turbo-261215",
            True,
        ),
        (
            "https://ark.cn-beijing.volces.com/api/v3",
            "doubao-seed-2-1-lite-260915-latest",
            False,
        ),
        (
            "https://ark.cn-beijing.volces.com/v1",
            "doubao-seed-2-1-lite-260915",
            False,
        ),
    ],
)
async def test_internal_volcengine_vision_sends_top_level_thinking(
    endpoint, model, expect_disabled
):
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_fixture",
                "object": "chat.completion",
                "created": 1,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(receive))
    client = AsyncOpenAI(api_key="fixture-key", base_url=endpoint, http_client=http)
    adapter = SimpleNamespace(
        client=client,
        base_url=endpoint,
        config={"internal_redact_content": True},
        _extract_usage_tokens=lambda _usage: (None, None, None),
        _log_upstream_request=lambda **_kwargs: None,
    )
    data_url = "data:image/png;base64,YQ=="
    messages = [
        ChatMessage(
            role="user",
            content="Describe the image",
            attachments=[{"type": "image", "mime_type": "image/png", "url": data_url}],
        )
    ]
    params = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe the image"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "extra_body": {
            "thinking": {"type": "enabled"},
            "enable_thinking": True,
            "caller_option": "discard-me",
        },
    }
    try:
        await execute_chat_via_chat_completions(
            adapter=adapter,
            request_params=params,
            messages=messages,
            model=model,
        )
    finally:
        await client.close()

    assert len(requests) == 1
    body = json.loads(requests[0].content)
    if expect_disabled:
        assert body["thinking"] == {"type": "disabled"}
    else:
        assert "thinking" not in body
    assert "enable_thinking" not in body
    assert "caller_option" not in body
    assert "extra_body" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("internal", "endpoint", "model", "expect_disabled"),
    [
        (
            True,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen3.7-plus",
            True,
        ),
        (
            True,
            "https://llm-example.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/",
            "qwen3.7-plus-2026-05-26",
            True,
        ),
        (
            True,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen4-max",
            True,
        ),
        (
            True,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen3.7-plus-latest",
            False,
        ),
        (True, "https://other.example.test/v1", "qwen3.7-plus", False),
        (
            False,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen3.7-plus",
            False,
        ),
        (
            False,
            "https://ark.cn-beijing.volces.com/api/v3",
            "doubao-seed-2-2-turbo-261215",
            False,
        ),
        (
            False,
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-260910",
            False,
        ),
        (
            False,
            "https://ark.cn-beijing.volces.com/api/v3",
            "deepseek-v4-1-flash-261017",
            False,
        ),
        (
            True,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen3.5-flash",
            True,
        ),
    ],
)
async def test_internal_vision_request_sends_fixed_thinking_flag_on_wire(
    internal, endpoint, model, expect_disabled
):
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_fixture",
                "object": "chat.completion",
                "created": 1,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(receive))
    client = AsyncOpenAI(
        api_key="fixture-key",
        base_url=endpoint,
        http_client=http,
    )
    adapter = SimpleNamespace(
        client=client,
        base_url=endpoint,
        config={"internal_redact_content": internal},
        _extract_usage_tokens=lambda _usage: (None, None, None),
        _log_upstream_request=lambda **_kwargs: None,
    )
    data_url = "data:image/png;base64,YQ=="
    messages = [
        ChatMessage(
            role="user",
            content="Describe the image",
            attachments=[{"type": "image", "mime_type": "image/png", "url": data_url}],
        )
    ]
    params = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe the image"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "extra_body": {"enable_thinking": True, "caller_option": "discard-me"},
    }
    try:
        await execute_chat_via_chat_completions(
            adapter=adapter,
            request_params=params,
            messages=messages,
            model=model,
        )
    finally:
        await client.close()

    assert len(requests) == 1
    body = json.loads(requests[0].content)
    if not internal:
        assert "thinking" not in body
        assert body["enable_thinking"] is True
        assert body["caller_option"] == "discard-me"
    elif expect_disabled:
        assert body["enable_thinking"] is False
        assert "caller_option" not in body
    else:
        assert "enable_thinking" not in body
        assert "caller_option" not in body
    assert "extra_body" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ark", "model", "enabled"),
    [
        (True, "doubao-seed-2-1-lite-260915", True),
        (True, "doubao-seed-2-2-turbo-261215", True),
        (True, "doubao-seed-2-2-turbo-261215", False),
        (True, "deepseek-v4-1-flash-economy-261017", True),
        (False, "qwen3.7-plus", True),
    ],
)
async def test_internal_vision_deep_thinking_is_enabled_on_wire(ark, model, enabled):
    from app.ai.business_vision_policy import VISION_DEEP_THINKING

    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_fixture",
                "object": "chat.completion",
                "created": 1,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    endpoint = (
        "https://ark.cn-beijing.volces.com/api/v3"
        if ark
        else "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(receive))
    client = AsyncOpenAI(api_key="fixture-key", base_url=endpoint, http_client=http)
    adapter = SimpleNamespace(
        client=client,
        base_url=endpoint,
        config={"internal_redact_content": True},
        _extract_usage_tokens=lambda _usage: (None, None, None),
        _log_upstream_request=lambda **_kwargs: None,
    )
    data_url = "data:image/png;base64,YQ=="
    messages = [
        ChatMessage(
            role="user",
            content="Describe the image",
            attachments=[{"type": "image", "mime_type": "image/png", "url": data_url}],
        )
    ]
    params = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe the image"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "extra_body": {"enable_thinking": False, "caller_option": "discard-me"},
    }
    token = VISION_DEEP_THINKING.set(enabled)
    try:
        await execute_chat_via_chat_completions(
            adapter=adapter,
            request_params=params,
            messages=messages,
            model=model,
        )
    finally:
        VISION_DEEP_THINKING.reset(token)
        await client.close()

    body = json.loads(requests[0].content)
    if ark:
        assert body["thinking"]["type"] == ("enabled" if enabled else "disabled")
        assert "enable_thinking" not in body
    else:
        assert body["enable_thinking"] is True
        assert "thinking" not in body
    assert "deep_thinking" not in body
    assert "caller_option" not in body
    assert "extra_body" not in body


@pytest.mark.asyncio
async def test_regular_chat_request_does_not_apply_vision_thinking_policy():
    requests: list[httpx.Request] = []

    def receive(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "qwen3.7-plus",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    endpoint = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    http = httpx.AsyncClient(transport=httpx.MockTransport(receive))
    client = AsyncOpenAI(api_key="fixture-key", base_url=endpoint, http_client=http)
    adapter = SimpleNamespace(
        client=client,
        base_url=endpoint,
        config={"internal_redact_content": False},
        _extract_usage_tokens=lambda _usage: (None, None, None),
        _log_upstream_request=lambda **_kwargs: None,
    )
    messages = [ChatMessage(role="user", content="Hello")]
    params = {
        "model": "qwen3.7-plus",
        "messages": [{"role": "user", "content": "Hello"}],
        "extra_body": {"enable_thinking": True},
    }
    try:
        await execute_chat_via_chat_completions(
            adapter=adapter,
            request_params=params,
            messages=messages,
            model="qwen3.7-plus",
        )
    finally:
        await client.close()

    assert len(requests) == 1
    assert json.loads(requests[0].content)["enable_thinking"] is True
