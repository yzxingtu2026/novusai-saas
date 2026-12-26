"""BusinessVisionService contract tests without a database or model request."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.ai.business_vision import BusinessVisionService
from app.ai.types import ChatMessage, ChatResponse
from app.ai.usage_recorder_core import UsageRecorder
from app.exceptions import AuthorizationException, BusinessException


def _image_bytes(image_format: str = "PNG", *, size: tuple[int, int] = (8, 8)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (30, 80, 120)).save(output, format=image_format)
    return output.getvalue()


def _tenant() -> SimpleNamespace:
    return SimpleNamespace(
        is_deleted=False,
        is_active=True,
        plan_id=1,
        tenant_plan=SimpleNamespace(
            is_deleted=False,
            is_active=True,
            features={"ai_enabled": True},
        ),
    )


@pytest.fixture
def service(monkeypatch) -> BusinessVisionService:
    db = SimpleNamespace(get=AsyncMock(return_value=_tenant()))
    svc = BusinessVisionService(db, 7)
    provider = SimpleNamespace(
        id=11,
        code="vision-provider",
        name="Vision provider",
        is_active=True,
        is_deleted=False,
    )
    model = SimpleNamespace(
        id=13,
        code="vision-model",
        name="Vision model",
        supports_vision=True,
        max_output_tokens=512,
        provider=provider,
        config=None,
    )
    svc.model_repo.get_ready_chat_with_active_provider = AsyncMock(return_value=model)
    svc.api_key_repo.get_available_key = AsyncMock(return_value=object())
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
        safe_metadata={"task": "business_vision", "image_bytes": 123},
    )

    kwargs = recorder.call_log_service.log_call_async.await_args.kwargs
    assert "secret prompt" not in str(kwargs)
    assert "provider saw" not in str(kwargs)
    assert kwargs["request_data"]["image_bytes"] == 123
