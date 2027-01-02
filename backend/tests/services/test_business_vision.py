"""Test type: structural. BusinessVisionService contracts with no live provider."""

from __future__ import annotations

import base64
import io
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import anyio
import httpx
import pytest
from openai import AsyncOpenAI
from PIL import Image, PngImagePlugin

from app.ai.adapters import AdapterRegistry
from app.ai.adapters.openai_adapter import OpenAIAdapter
from app.ai.business_vision import BusinessVisionService
from app.ai.exceptions import ProviderError
from app.ai.gateway import AIGateway, AIResponseCache
from app.ai.quota_exceptions import QuotaExceeded
from app.ai.rate_limiter import RateLimitExceeded
from app.ai.types import ChatMessage, ChatResponse
from app.ai.usage_recorder_core import UsageRecorder
from app.core.data_permission import data_permission_ctx
from app.core.security import TOKEN_SCOPE_TENANT_ADMIN
from app.exceptions import AuthorizationException, BusinessException, NotFoundException
from app.models.tenant import Tenant, TenantPlan

pytestmark = pytest.mark.structural


def _image_bytes(image_format: str = "PNG", *, size: tuple[int, int] = (8, 8)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (30, 80, 120)).save(output, format=image_format)
    return output.getvalue()


def _tenant() -> Tenant:
    return Tenant(
        id=7,
        quota={},
        is_deleted=False,
        is_active=True,
        plan_id=1,
        tenant_plan=TenantPlan(
            id=1,
            is_deleted=False,
            is_active=True,
            features={"ai_enabled": True},
        ),
    )


@pytest.fixture
def service(monkeypatch) -> BusinessVisionService:
    db = SimpleNamespace(get=AsyncMock(return_value=_tenant()), commit=AsyncMock())
    db.in_transaction = lambda: False
    svc = BusinessVisionService(db, 7)

    @asynccontextmanager
    async def isolated():
        yield svc

    monkeypatch.setattr(svc, "_isolated_service", isolated)
    provider = SimpleNamespace(
        id=11,
        type="openai_compatible",
        config=None,
        base_url="https://synthetic.example.test/v1",
        code="vision-provider",
        name="Vision provider",
        is_active=True,
        is_deleted=False,
    )
    model = SimpleNamespace(
        id=13,
        is_active=True,
        is_deleted=False,
        type="chat",
        provider_id=11,
        max_image_count=1,
        max_image_size_mb=1,
        input_price_per_1k=1,
        output_price_per_1k=2,
        code="vision-model",
        name="Vision model",
        supports_vision=True,
        max_output_tokens=512,
        provider=provider,
        config=None,
    )
    svc.model_repo.get_ready_chat_with_active_provider = AsyncMock(return_value=model)
    svc.model_repo.list_ready_vision_models = AsyncMock(return_value=[model])
    svc.api_key_repo.get_available_keys_with_load_balancing = AsyncMock(
        return_value=[
            SimpleNamespace(
                provider_id=11,
                owner_tenant_id=7,
                scope="selected_tenants",
                is_active=True,
                is_deleted=False,
                is_available=lambda: True,
                decrypt_key=lambda: "synthetic",
                increment_usage=Mock(),
            )
        ]
    )
    svc.gateway.chat = AsyncMock(
        return_value=ChatResponse(message=ChatMessage(role="assistant", content="ok"))
    )
    return svc


@pytest.mark.asyncio
async def test_analyze_sends_real_multimodal_image_and_safe_gateway_options(service):
    response = await service.analyze(
        model_id=13,
        image_bytes=_image_bytes("PNG"),
        mime_type="image/png",
        prompt="describe this image",
    )

    assert response.message.content == "ok"
    kwargs = service.gateway.chat.await_args.kwargs
    assert kwargs["call_type"] == "internal_tool"
    assert kwargs["cache_enabled"] is False
    assert kwargs["allow_failover"] is False
    assert kwargs["redact_call_content"] is True
    message = kwargs["messages"][0]
    assert message.attachments[0]["url"].startswith("data:image/png;base64,")
    assert message.attachments[0]["type"] == "image"
    assert "describe this image" not in str(kwargs["call_log_metadata"])


@pytest.mark.asyncio
async def test_deep_thinking_is_strict_and_context_is_restored(service):
    from app.ai.business_vision_policy import VISION_DEEP_THINKING

    for value in (None, 1, "true", [], {}):
        with pytest.raises(BusinessException):
            await service.analyze(
                model_id=13,
                image_bytes=_image_bytes("PNG"),
                mime_type="image/png",
                prompt="describe this image",
                deep_thinking=value,
            )
        assert VISION_DEEP_THINKING.get() is None


@pytest.mark.asyncio
async def test_deep_thinking_support_is_reported_and_enabled_per_call(service):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.code = "qwen3.7-plus"
    model.provider.base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"

    options = await service.list_authorized_vision_models()
    assert options[0]["supports_deep_thinking"] is True

    await service.analyze(
        model_id=13,
        image_bytes=_image_bytes("PNG"),
        mime_type="image/png",
        prompt="describe this image",
        deep_thinking=True,
    )
    from app.ai.business_vision_policy import VISION_DEEP_THINKING

    assert VISION_DEEP_THINKING.get() is None


@pytest.mark.asyncio
async def test_deepseek_vision_thinking_support_is_reported(service):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.code = "deepseek-v4-1-flash-economy-261017"
    model.provider.base_url = "https://ark.cn-beijing.volces.com/api/v3"

    options = await service.list_authorized_vision_models()

    assert options[0]["supports_deep_thinking"] is True


@pytest.mark.asyncio
async def test_analyze_rejects_invalid_and_oversized_dimensions(service):
    with pytest.raises(BusinessException):
        await service.analyze(
            model_id=13,
            image_bytes=b"not-an-image",
            mime_type="image/png",
            prompt="describe",
        )

    with pytest.raises(BusinessException):
        await service.analyze(
            model_id=13,
            image_bytes=_image_bytes("PNG", size=(4097, 1)),
            mime_type="image/png",
            prompt="describe",
        )


@pytest.mark.asyncio
async def test_preflight_reports_no_authorized_model(service):
    service.model_repo.list_ready_vision_models = AsyncMock(return_value=[])

    result = await service.get_vision_model_options()

    assert result == {
        "available": False,
        "models": [],
        "reason": "no_authorized_vision_model",
    }


@pytest.mark.asyncio
async def test_analyze_requires_an_active_enterprise(service):
    service.db.get = AsyncMock(
        return_value=SimpleNamespace(
            is_deleted=False,
            is_active=False,
            plan_id=None,
            tenant_plan=None,
        )
    )

    with pytest.raises(AuthorizationException):
        await service.analyze(
            model_id=13,
            image_bytes=_image_bytes(),
            mime_type="image/png",
            prompt="describe",
        )


@pytest.mark.asyncio
async def test_model_authorization_is_tenant_scoped(service):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.config = {"authorized_tenant_ids": [99]}

    with pytest.raises(AuthorizationException):
        await service.analyze(
            model_id=13,
            image_bytes=_image_bytes(),
            mime_type="image/png",
            prompt="describe",
        )


@pytest.mark.asyncio
async def test_failure_audit_redacts_prompt_and_image():
    recorder = UsageRecorder.__new__(UsageRecorder)
    recorder.call_log_service = SimpleNamespace(log_call_async=AsyncMock())
    recorder.db = SimpleNamespace()
    provider = SimpleNamespace(id=11)

    await recorder.log_call_failure(
        error=RuntimeError("provider saw secret prompt"),
        start_time=0,
        provider=provider,
        model="vision-model",
        model_id=13,
        messages=[ChatMessage(role="user", content="secret prompt")],
        temperature=0,
        max_tokens=256,
        top_p=1,
        tools=None,
        request_type="chat",
        tenant_id=7,
        call_type="internal_tool",
        redact_content=True,
        safe_metadata={
            "task": "secret prompt",
            "image_bytes": 123,
            "image_mime": "secret prompt",
            "content": "secret prompt",
        },
        turn_record={"selected_skill_names": ["secret prompt"]},
        route_reason="secret prompt",
        protocol_path="secret prompt",
        context_sources=["secret prompt"],
        billing_context={"payload": "secret prompt"},
        breach_retry_result="secret prompt",
    )

    kwargs = recorder.call_log_service.log_call_async.await_args.kwargs
    assert "secret prompt" not in str(kwargs)
    assert "provider saw" not in str(kwargs)
    assert kwargs["request_data"]["image_bytes"] == 123
    assert kwargs["billing_context"] == {"billing_tenant_id": 7}
    assert kwargs["input_tokens"] is None
    assert kwargs["cost"] is None


@pytest.mark.parametrize(
    ("job_id", "trigger"),
    [
        (1, "manual"),
        (7, "automatic"),
        (None, None),
    ],
)
def test_job_context_accepts_only_complete_valid_pairs(job_id, trigger):
    BusinessVisionService._validate_job_context(job_id, trigger)


@pytest.mark.parametrize(
    ("job_id", "trigger"),
    [
        (1, None),
        (None, "manual"),
        (0, "manual"),
        (True, "manual"),
        (1, "scheduled"),
        (1, []),
    ],
)
def test_job_context_rejects_partial_or_invalid_pairs(job_id, trigger):
    with pytest.raises(BusinessException):
        BusinessVisionService._validate_job_context(job_id, trigger)


@pytest.mark.asyncio
async def test_verified_tenant_admin_identity_is_resolved_from_permission_context(
    service,
):
    service.db.get.return_value = SimpleNamespace(
        id=19, tenant_id=7, is_active=True, is_deleted=False
    )
    token = data_permission_ctx.set(
        {
            "current_tenant_id": 7,
            "current_user_id": 19,
            "current_user_scope": TOKEN_SCOPE_TENANT_ADMIN,
        }
    )
    try:
        assert await service._resolve_verified_identity() == 19
    finally:
        data_permission_ctx.reset(token)


@pytest.mark.asyncio
async def test_identity_with_wrong_tenant_admin_ownership_is_rejected(service):
    service.db.get.return_value = SimpleNamespace(
        id=19, tenant_id=8, is_active=True, is_deleted=False
    )
    token = data_permission_ctx.set(
        {
            "current_tenant_id": 7,
            "current_user_id": 19,
            "current_user_scope": TOKEN_SCOPE_TENANT_ADMIN,
        }
    )
    try:
        with pytest.raises(AuthorizationException):
            await service._resolve_verified_identity()
    finally:
        data_permission_ctx.reset(token)


async def _analyze(service, **overrides):
    return await service.analyze(
        **dict(
            {
                "model_id": 13,
                "image_bytes": _image_bytes(),
                "mime_type": "image/png",
                "prompt": "private-description",
            },
            **overrides,
        )
    )


@pytest.mark.parametrize(
    "ids",
    [
        "7",
        "17",
        7,
        True,
        None,
        {"7": True},
        [],
        [7, 0],
        [7, False],
        [7, "9"],
        [7, -1],
        [7, 1.0],
        [7, None],
    ],
)
@pytest.mark.asyncio
async def test_restrictions_must_be_integer_lists(service, ids):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.config = {"authorized_tenant_ids": ids}
    assert await service.list_authorized_vision_models() == []
    with pytest.raises(AuthorizationException):
        await _analyze(service)
    service.gateway.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_preflight_and_execution_check_the_same_eligibility(service):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    tenant = service.db.get.return_value
    key = service.api_key_repo.get_available_keys_with_load_balancing.return_value[0]
    model.config = {"authorized_tenant_ids": [7], "tenant_ids": [7, 8]}
    assert await service.list_authorized_vision_models() == []
    model.config = {"authorized_tenant_ids": [7], "tenant_ids": [7]}
    tenant.tenant_plan.features = {"ai_enabled": False}
    for quota in ({}, {"ai_enabled": False}, {"ai_enabled": "false"}):
        tenant.quota = quota
        with pytest.raises(AuthorizationException):
            await service.list_authorized_vision_models()
        with pytest.raises(AuthorizationException):
            await _analyze(service)
    tenant.quota = {"ai_enabled": True}
    assert (await service.list_authorized_vision_models())[0]["id"] == 13
    tenant.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(AuthorizationException):
        await _analyze(service)
    tenant.expires_at = None
    token = data_permission_ctx.set({"current_tenant_id": 8})
    try:
        with pytest.raises(AuthorizationException):
            await _analyze(service)
    finally:
        data_permission_ctx.reset(token)
    for target, prop, value in (
        (model, "type", "embedding"),
        (model, "supports_vision", False),
        (model, "max_image_count", 0),
        (model, "max_image_size_mb", 0),
        (model.provider, "is_active", False),
        (model.provider, "type", "custom"),
        (key, "owner_tenant_id", 9),
        (key, "scope", "admin_only"),
    ):
        old = getattr(target, prop)
        setattr(target, prop, value)
        assert await service.list_authorized_vision_models() == []
        with pytest.raises((BusinessException, NotFoundException)):
            await _analyze(service)
        setattr(target, prop, old)
    service.gateway.chat.assert_not_awaited()
    key.owner_tenant_id = None
    key.scope = "global_shared"
    assert (await service.get_vision_model_options())["available"] is True
    await _analyze(service, max_tokens=1024)
    assert service.gateway.chat.await_args.kwargs["max_tokens"] == 512


@pytest.mark.asyncio
async def test_rejects_untrusted_input_before_sending(service):
    animated = io.BytesIO()
    Image.new("RGB", (4, 4), "black").save(
        animated,
        format="PNG",
        save_all=True,
        append_images=[Image.new("RGB", (4, 4), "red")],
    )
    for values in (
        {"image_bytes": animated.getvalue()},
        {"image_bytes": b""},
        {"image_bytes": "https://synthetic.example.test/no"},
        {"image_bytes": _image_bytes() + b"a" * (1024 * 1024)},
        {"mime_type": "image/jpeg"},
        {"mime_type": "image/svg+xml"},
        {"max_tokens": True},
        {"max_tokens": 0},
        {"max_tokens": 1.5},
        {"max_tokens": 16385},
        {"prompt": " "},
        {"prompt": "a" * 4001},
    ):
        with pytest.raises(BusinessException):
            await _analyze(service, **values)
    service.gateway.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_output_budget_accepts_16384_and_clips_to_model_limit(service):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.max_output_tokens = 16384

    await _analyze(service, max_tokens=16384)

    assert service.gateway.chat.await_args.kwargs["max_tokens"] == 16384

    model.max_output_tokens = 1024
    await _analyze(service, max_tokens=16384)

    assert service.gateway.chat.await_args.kwargs["max_tokens"] == 1024


def _gateway(service, monkeypatch, wire):
    model = service.model_repo.get_ready_chat_with_active_provider.return_value
    model.provider.config = {
        "protocol_capabilities": {"primary_wire_api": wire, "allowed_wire_apis": [wire]}
    }
    key = service.api_key_repo.get_available_keys_with_load_balancing.return_value[0]
    from contextlib import nullcontext

    from app.ai.usage_recorder_context import UsageMeteringContext

    gateway = AIGateway(service.db)
    gateway.api_key_repo.admit = Mock(return_value=nullcontext(True))
    gateway.api_key_repo.record_successful_usage = AsyncMock()
    service.gateway = gateway
    gateway.provider_repo.get_by_code = AsyncMock(return_value=model.provider)
    gateway.api_key_repo.get_available_keys_with_load_balancing = AsyncMock(
        return_value=[key]
    )
    gateway._get_model = AsyncMock(return_value=model)
    gateway.usage_recorder.check_rate_and_quota = AsyncMock(
        return_value=UsageMeteringContext()
    )
    gateway.usage_recorder.record_usage_and_adjust = AsyncMock()
    gateway.usage_recorder.call_log_service.log_call_async = AsyncMock()
    gateway.failover.get_fallback_model = AsyncMock(
        side_effect=AssertionError("unexpected fallback")
    )
    monkeypatch.setattr(
        AdapterRegistry, "_adapters", {"openai_compatible": OpenAIAdapter}
    )
    for name in ("get", "set"):
        monkeypatch.setattr(
            AIResponseCache,
            name,
            AsyncMock(side_effect=AssertionError("unexpected cache access")),
        )
    return gateway


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["deepseek-v4-1-flash-260910", "deepseek-v4-1-flash-261017"]
)
@pytest.mark.parametrize(
    ("wire", "options", "expected"),
    [
        ("chat_completions", {}, "disabled"),
        ("chat_completions", {"deep_thinking": False}, "disabled"),
        ("chat_completions", {"deep_thinking": True}, "enabled"),
        ("responses", {}, None),
    ],
)
async def test_ark_flash_vision_capability_and_sdk_request(
    service, monkeypatch, code, wire, options, expected
):
    """#282: check the final SDK payload and reject retries on a transient 503."""
    gateway = _gateway(service, monkeypatch, wire)
    model = gateway._get_model.return_value
    model.code = code
    model.provider.base_url = "https://ark.cn-beijing.volces.com/api/v3/"
    model.max_output_tokens = 4864
    models = await service.list_authorized_vision_models()
    requests = []

    def receive(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(503, json={"error": {"message": "unavailable"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http:
        client = AsyncOpenAI(
            api_key="synthetic", base_url=model.provider.base_url, http_client=http
        )
        monkeypatch.setattr(
            "app.ai.adapters.openai_adapter.build_openai_client",
            lambda **_kwargs: client,
        )
        if wire == "responses":
            with pytest.raises(BusinessException):
                await _analyze(service, deep_thinking=True)
            assert requests == []
        with pytest.raises(ProviderError):
            await _analyze(service, max_tokens=8192, **options)

    assert len(requests) == 1
    path, body = requests[0]
    assert body["model"] == code
    assert "deep_thinking" not in body and "enable_thinking" not in body
    if wire == "responses":
        assert path == "/api/v3/responses"
        assert "thinking" not in body
        assert body["max_output_tokens"] == 4864
    else:
        assert path == "/api/v3/chat/completions"
        assert body["thinking"] == {"type": expected}
        assert body["max_tokens"] == 4864
    assert models[0]["supports_deep_thinking"] is (wire == "chat_completions")
    gateway.failover.get_fallback_model.assert_not_awaited()


@pytest.mark.parametrize("wire", ["chat_completions", "responses"])
@pytest.mark.parametrize("case", ["ok", "error", "missing_image"])
@pytest.mark.asyncio
async def test_isolated_openai_sdk_wire_and_redaction(
    service, monkeypatch, wire, case, caplog
):
    caplog.set_level(logging.DEBUG, logger="openai._base_client")
    gateway = _gateway(service, monkeypatch, wire)
    recorder = gateway.usage_recorder
    requests = []
    logs = []
    import app.ai.adapters.openai_compatible.support.protocol_entrypoints as protocol
    import app.ai.adapters.openai_compatible.support.upstream_runtime as upstream
    import app.ai.retry_service as retry

    for module in (retry, protocol, upstream):
        monkeypatch.setattr(
            module,
            "logger",
            SimpleNamespace(
                **{
                    level: lambda *args, **kwargs: logs.append(str((args, kwargs)))
                    for level in ("info", "warning", "error", "debug")
                }
            ),
        )

    async def receive(request):
        requests.append((request.url.path, json.loads(request.content)))
        if case == "error":
            return httpx.Response(
                500,
                json={
                    "error": {
                        "message": "private-description data:image/png;base64,AAAA private-result",
                        "type": "server_error",
                    }
                },
            )
        if wire == "responses":
            return httpx.Response(
                200,
                json={
                    "id": "resp_1",
                    "object": "response",
                    "model": "test",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "id": "msg_1",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "private-result",
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                    "usage": {
                        "input_tokens": 24,
                        "output_tokens": 3,
                        "total_tokens": 27,
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "chat_1",
                "object": "chat.completion",
                "model": "test",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "private-result"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 24,
                    "completion_tokens": 3,
                    "total_tokens": 27,
                },
            },
        )

    if case == "missing_image":
        monkeypatch.setattr(
            OpenAIAdapter, "_resolve_image_url_for_llm", AsyncMock(return_value=None)
        )
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "private-comment")
    image = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(image, format="PNG", pnginfo=info)
    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http:
        client = AsyncOpenAI(
            api_key="synthetic",
            base_url="https://synthetic.example.test/v1",
            http_client=http,
        )
        monkeypatch.setattr(
            "app.ai.adapters.openai_adapter.build_openai_client",
            lambda **_kwargs: client,
        )
        if case == "ok":
            response = await _analyze(service, image_bytes=image.getvalue())
            assert response.message.content == "private-result"
            assert (
                response.raw_response is None
                and not response.metadata
                and not response.message.reasoning_content
            )
            service.db.commit.assert_awaited_once()
            gateway.api_key_repo.record_successful_usage.assert_awaited_once_with(
                service.api_key_repo.get_available_keys_with_load_balancing.return_value[
                    0
                ]
            )
        else:
            with pytest.raises(ProviderError) as caught:
                await _analyze(service, image_bytes=image.getvalue())
            assert (
                caught.value.original_error is None and caught.value.__context__ is None
            )
            logs.append(str(caught.value.to_dict()))
            gateway.api_key_repo.record_successful_usage.assert_not_awaited()
    assert len(requests) == (0 if case == "missing_image" else 1)
    if requests:
        path, body = requests[0]
        assert path == (
            "/v1/responses" if wire == "responses" else "/v1/chat/completions"
        )
        assert body["model"] == "vision-model" and not body.get("tools")
        assert "internal_redact_content" not in repr(body)
        parts = body["input" if wire == "responses" else "messages"][0]["content"]
        assert len(parts) == 2 and parts[0]["text"] == "private-description"
        url = (
            parts[1]["image_url"]
            if wire == "responses"
            else parts[1]["image_url"]["url"]
        )
        assert url.startswith("data:image/png;base64,")
        raw = base64.b64decode(url.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as clean:
            assert clean.size == (8, 8) and clean.getpixel((0, 0))[:3] == (255, 0, 0)
            assert "Comment" not in clean.info
    assert recorder.check_rate_and_quota.await_args.args[:2] == (7, 13)
    usage = recorder.record_usage_and_adjust.await_args.kwargs
    assert usage["total_tokens"] == (27 if case == "ok" else 0)
    assert (
        usage["estimated_input"] > 0
        and usage["metering_context"] is recorder.check_rate_and_quota.return_value
    )
    recorder.call_log_service.log_call_async.assert_awaited_once()
    event = recorder.call_log_service.log_call_async.await_args.kwargs
    assert event["call_type"] == "internal_tool" and event["tenant_id"] == 7
    assert (
        event["request_data"]["task"] == "business_vision"
        and event["request_data"]["image_mime"] == "image/png"
    )
    assert event["total_tokens"] == (usage["total_tokens"] if case == "ok" else None)
    assert event["user_type"] is None and event["user_id"] is None
    assert event["billing_context"]["billing_tenant_id"] == 7
    if case == "ok":
        assert event["response_data"]["usage_mode"] == "actual"
    for private in (
        "private-description",
        "private-result",
        "private-comment",
        "data:image/",
    ):
        assert private not in repr((event, logs, caplog.text))
    gateway.failover.get_fallback_model.assert_not_awaited()


@pytest.mark.asyncio
async def test_gateway_does_not_allow_model_reselection(service, monkeypatch):
    gateway = _gateway(service, monkeypatch, "responses")
    model = gateway._get_model.return_value
    gateway._get_model.return_value = SimpleNamespace(**dict(vars(model), id=999))
    with pytest.raises(BusinessException):
        await _analyze(service)
    gateway.usage_recorder.check_rate_and_quota.assert_not_awaited()


@pytest.mark.parametrize(
    "response",
    [
        ChatResponse(message=ChatMessage(role="assistant", content=" ")),
        ChatResponse(message=ChatMessage(role="system", content="invalid")),
        ChatResponse(
            message=ChatMessage(
                role="assistant", content="x", tool_calls=[{"name": "unsafe"}]
            )
        ),
        ChatResponse(
            message=ChatMessage(role="assistant", content="x"),
            tool_calls=[{"name": "unsafe"}],
        ),
        ChatResponse(
            message=ChatMessage(role="assistant", content="x"), finish_reason="length"
        ),
        ChatResponse(
            message=ChatMessage(role="assistant", content="x"),
            raw_response={"output": [{"role": "user", "type": "message"}]},
        ),
    ],
)
@pytest.mark.asyncio
async def test_invalid_answer_rejected_before_sanitizing(service, response):
    service.gateway.chat.return_value = response
    with pytest.raises(ProviderError):
        await _analyze(service)


@pytest.mark.parametrize("error", [QuotaExceeded, RateLimitExceeded, TimeoutError])
@pytest.mark.asyncio
async def test_rejected_reservation_is_audited_and_never_sent(
    service, monkeypatch, error
):
    gateway = _gateway(service, monkeypatch, "responses")
    gateway.usage_recorder.check_rate_and_quota.side_effect = error()
    gateway._execute_with_retry = AsyncMock()
    with pytest.raises(error):
        await _analyze(service)
    gateway._execute_with_retry.assert_not_awaited()
    gateway.usage_recorder.record_usage_and_adjust.assert_not_awaited()
    event = gateway.usage_recorder.call_log_service.log_call_async.await_args.kwargs
    assert (
        event["status"] == "failed"
        and event["response_data"]["error_type"] == error.__name__
    )
    assert "private-description" not in repr(event)
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelled_wire_releases_reservation_and_commits_failure(
    service, monkeypatch
):
    gateway = _gateway(service, monkeypatch, "chat_completions")
    recorder = gateway.usage_recorder
    with anyio.CancelScope() as scope:

        async def interrupted(**_kwargs):
            scope.cancel()
            await anyio.sleep_forever()

        async def cleanup(**_kwargs):
            await anyio.sleep(0)

        gateway._execute_with_retry = interrupted
        recorder.record_usage_and_adjust.side_effect = cleanup
        recorder.call_log_service.log_call_async.side_effect = cleanup
        gateway.db.commit.side_effect = cleanup
        await _analyze(service)
        pytest.fail("Cancellation must propagate")
    assert scope.cancelled_caught
    recorder.record_usage_and_adjust.assert_awaited_once()
    assert recorder.record_usage_and_adjust.await_args.kwargs["total_tokens"] == 0
    event = recorder.call_log_service.log_call_async.await_args.kwargs
    assert event["response_data"]["error_type"] == "CancelledError"
    assert event["status"] == "failed" and "private-description" not in repr(event)
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["tools", "estimated"])
async def test_invalid_upstream_answer_is_charged_and_missing_usage_marked(
    service, monkeypatch, case
):
    gateway = _gateway(service, monkeypatch, "chat_completions")
    key = service.api_key_repo.get_available_keys_with_load_balancing.return_value[0]
    raw = ChatResponse(message=ChatMessage(role="assistant", content="private-result"))
    if case == "tools":
        raw.total_tokens = 17
        raw.input_tokens = 15
        raw.output_tokens = 2
        raw.tool_calls = [{"name": "not-requested"}]
    gateway._execute_with_retry = AsyncMock(return_value=(raw, 0, key))
    if case == "tools":
        with pytest.raises(ProviderError):
            await _analyze(service)
    else:
        result = await _analyze(service)
        assert result.total_tokens == result.input_tokens + result.output_tokens > 0
    event = gateway.usage_recorder.call_log_service.log_call_async.await_args.kwargs
    assert event["status"] == ("failed" if case == "tools" else "success")
    assert event["response_data"]["usage_mode"] == (
        "actual" if case == "tools" else "estimated"
    )
    charged = gateway.usage_recorder.record_usage_and_adjust.await_args.kwargs[
        "total_tokens"
    ]
    assert charged == event["total_tokens"] > 0
    assert "private-result" not in repr(event) and "not-requested" not in repr(event)
    if case == "tools":
        assert charged == 17


@pytest.mark.asyncio
async def test_sdk_logging_guard_is_local_to_one_task(caplog):
    from app.ai.business_vision_policy import private_sdk_logging

    logger = logging.getLogger("openai._base_client")
    caplog.set_level(logging.DEBUG, logger=logger.name)
    entered = anyio.Event()
    complete = anyio.Event()

    async def private():
        with private_sdk_logging():
            entered.set()
            await complete.wait()
            logger.debug("private-vision")

    async with anyio.create_task_group() as group:
        group.start_soon(private)
        await entered.wait()
        logger.debug("unrelated-call")
        complete.set()
    logger.debug("after-vision")
    assert "private-vision" not in caplog.text
    assert "unrelated-call" in caplog.text and "after-vision" in caplog.text


@pytest.mark.parametrize(
    ("fmt", "mime"),
    [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")],
)
def test_metadata_removed_without_resizing(fmt, mime):
    source = io.BytesIO()
    exif = Image.Exif()
    exif[270] = "synthetic-metadata"
    exif[274] = 6
    Image.new("RGB", (5, 8), "red").save(source, format=fmt, exif=exif)
    data, kind = BusinessVisionService._validate_and_strip_image(
        source.getvalue(), mime
    )
    assert kind == mime
    with Image.open(io.BytesIO(data)) as output:
        assert output.size == (8, 5) and output.format == fmt
        assert not output.getexif()


@pytest.mark.asyncio
async def test_settlement_timeout_after_response_is_not_a_retry(service, monkeypatch):
    gateway = _gateway(service, monkeypatch, "chat_completions")
    key = service.api_key_repo.get_available_keys_with_load_balancing.return_value[0]
    raw = ChatResponse(
        message=ChatMessage(role="assistant", content="private-result"),
        input_tokens=5,
        output_tokens=2,
        total_tokens=7,
    )
    gateway._execute_with_retry = AsyncMock(return_value=(raw, 0, key))
    gateway.usage_recorder.record_usage_and_adjust.side_effect = TimeoutError()
    await _analyze(service)
    gateway._execute_with_retry.assert_awaited_once()
    gateway.api_key_repo.record_successful_usage.assert_awaited_once_with(key)
    event = gateway.usage_recorder.call_log_service.log_call_async.await_args.kwargs
    assert (event["status"], event["total_tokens"]) == ("success", 7)
    assert "private-result" not in repr(event)
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("unsupported", ["protocol", "endpoint", "model"])
async def test_unsupported_vision_thinking_never_reaches_gateway(service, unsupported):
    item = service.model_repo.get_ready_chat_with_active_provider.return_value
    item.code = "qwen3.7-plus" if unsupported != "model" else "other"
    if unsupported != "endpoint":
        item.provider.base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    if unsupported == "protocol":
        item.provider.config = {
            "protocol_capabilities": {
                "primary_wire_api": "responses",
                "allowed_wire_apis": ["responses"],
            }
        }
    assert (await service.list_authorized_vision_models())[0][
        "supports_deep_thinking"
    ] is False
    with pytest.raises(BusinessException):
        await service.analyze(
            model_id=13,
            image_bytes=_image_bytes(),
            mime_type="image/png",
            prompt="print",
            deep_thinking=True,
        )
    service.gateway.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_vision_thinking_isolated_after_error(service):
    import asyncio

    from app.ai.business_vision_policy import VISION_DEEP_THINKING

    item = service.model_repo.get_ready_chat_with_active_provider.return_value
    item.code = "doubao-seed-2-1-lite-260915"
    item.provider.base_url = "https://ark.cn-beijing.volces.com/api/v3"
    assert (await service.list_authorized_vision_models())[0][
        "supports_deep_thinking"
    ] is True
    barrier = asyncio.Barrier(2)

    async def record(**kwargs):
        await asyncio.wait_for(barrier.wait(), 2)
        assert VISION_DEEP_THINKING.get() is (kwargs["messages"][0].content == "deep")
        raise ProviderError()

    service.gateway.chat.side_effect = record

    async def one(enabled):
        with pytest.raises(ProviderError):
            await service.analyze(
                model_id=13,
                image_bytes=_image_bytes(),
                mime_type="image/png",
                prompt="deep" if enabled else "fast",
                deep_thinking=enabled,
            )
        assert VISION_DEEP_THINKING.get() is None

    await asyncio.gather(one(True), one(False))
    assert service.gateway.chat.await_count == 2
