"""Test type: behavioral. Exercise the real catalog, gateway and after-commit audit.

Only fictional tenants and images in a disposable loopback PostgreSQL database.
The SDK sends through MockTransport, and Redis/Celery calls are intercepted.
"""

from __future__ import annotations

import io
import os
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from openai import AsyncOpenAI
from PIL import Image
from sqlalchemy import event, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, CreateTable, DropSchema

from app.ai.adapters import AdapterRegistry
from app.ai.adapters.openai_adapter import OpenAIAdapter
from app.ai.business_vision import BusinessVisionService
from app.ai.exceptions import ProviderError
from app.ai.usage_recorder_context import UsageMeteringContext
from app.ai.usage_recorder_core import UsageRecorder
from app.exceptions import AuthorizationException
from app.models.ai import AIModel, AIProvider, ProviderApiKey
from app.models.auth.permission import Permission
from app.models.tenant import Tenant, TenantPlan
from app.models.tenant.tenant_domain import TenantDomain
from app.models.tenant.tenant_plan import tenant_plan_permissions

_DSN = os.environ.get("BUSINESS_VISION_POSTGRES_DSN")
pytestmark = [
    pytest.mark.behavioral,
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="Disposable PostgreSQL fixture required"),
]


@pytest_asyncio.fixture
async def sessions():
    url = make_url(_DSN)
    assert (url.drivername, url.host, url.username, url.database) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "audit_fixture",
        "cloud_fixture",
    )
    schema = "vision_" + uuid4().hex
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(CreateSchema(schema))
            for model in (
                TenantPlan,
                Tenant,
                TenantDomain,
                Permission,
                AIProvider,
                AIModel,
                ProviderApiKey,
            ):
                await connection.execute(
                    CreateTable(model.__table__, include_foreign_key_constraints=[])
                )
            await connection.execute(CreateTable(tenant_plan_permissions))
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory.begin() as db:
            db.add_all(
                [
                    TenantPlan(
                        id=1,
                        name="Synthetic",
                        code="synthetic",
                        features={"ai_enabled": True},
                    ),
                    Tenant(id=7, name="One", code="one", plan_id=1),
                    Tenant(id=8, name="Two", code="two", plan_id=1),
                    AIProvider(
                        id=11,
                        name="Provider",
                        code="provider",
                        base_url="https://vision.example.test/v1",
                        type="openai_compatible",
                        config={
                            "protocol_capabilities": {
                                "primary_wire_api": "chat_completions",
                                "allowed_wire_apis": ["chat_completions"],
                            }
                        },
                    ),
                    AIModel(
                        id=13,
                        name="Vision",
                        code="vision",
                        provider_id=11,
                        supports_vision=True,
                    ),
                    AIModel(
                        id=14,
                        name="Text",
                        code="text",
                        provider_id=11,
                        supports_vision=False,
                    ),
                    AIModel(
                        id=15,
                        name="Hidden",
                        code="hidden",
                        provider_id=11,
                        supports_vision=True,
                        config={"authorized_tenant_ids": [8]},
                    ),
                    ProviderApiKey(
                        id=1,
                        provider_id=11,
                        name="admin",
                        scope="admin_only",
                        encrypted_key="unused",
                    ),
                    ProviderApiKey(
                        id=2,
                        provider_id=11,
                        name="tenant",
                        scope="selected_tenants",
                        owner_tenant_id=7,
                        encrypted_key="unused",
                    ),
                ]
            )
        yield factory
    finally:
        async with engine.begin() as connection:
            await connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()


async def test_committed_catalog_and_tenant_specific_keys(sessions):
    async with sessions() as caller:
        one = BusinessVisionService(caller, 7)
        two = BusinessVisionService(caller, 8)
        assert [item["id"] for item in await one.list_authorized_vision_models()] == [
            13
        ]
        assert await two.list_authorized_vision_models() == []
        async with sessions.begin() as admin:
            admin.add(
                ProviderApiKey(
                    id=4,
                    provider_id=11,
                    name="exhausted",
                    scope="selected_tenants",
                    owner_tenant_id=7,
                    usage_limit=1,
                    usage_count=1,
                    encrypted_key="unused",
                )
            )
        assert [item["id"] for item in await one.list_authorized_vision_models()] == [
            13
        ]
        async with sessions.begin() as admin:
            admin.add(
                ProviderApiKey(
                    id=3,
                    provider_id=11,
                    name="shared",
                    scope="global_shared",
                    encrypted_key="unused",
                )
            )
        assert {item["id"] for item in await two.list_authorized_vision_models()} == {
            13,
            15,
        }
        async with sessions.begin() as admin:
            tenant = await admin.get(Tenant, 8)
            tenant.quota = {"ai_enabled": False}
        with pytest.raises(AuthorizationException):
            await two.list_authorized_vision_models()
        assert not caller.in_transaction()


@pytest.mark.parametrize("error", [False, True])
async def test_only_gateway_transaction_commits_and_redacted_audit_reaches_queue(
    sessions, monkeypatch, error
):
    from app.tasks.ai import log_ai_call_task

    queue = Mock()
    monkeypatch.setattr(log_ai_call_task, "delay", queue)
    monkeypatch.setattr(
        AdapterRegistry, "_adapters", {"openai_compatible": OpenAIAdapter}
    )
    monkeypatch.setattr(
        ProviderApiKey,
        "decrypt_key",
        lambda self: "tenant-test" if self.id == 2 else "wrong",
    )
    monkeypatch.setattr(
        UsageRecorder,
        "check_rate_and_quota",
        AsyncMock(return_value=UsageMeteringContext()),
    )
    monkeypatch.setattr(UsageRecorder, "record_usage_and_adjust", AsyncMock())
    seen = []

    async def receive(request):
        seen.append(request.headers["authorization"])
        if error:
            return httpx.Response(
                500,
                json={
                    "error": {
                        "message": "business-secret private-image",
                        "type": "server_error",
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "chat",
                "object": "chat.completion",
                "created": 1,
                "model": "vision",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "private-result"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 3,
                    "total_tokens": 15,
                },
            },
        )

    raw = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(raw, format="JPEG")
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http,
        sessions() as caller,
    ):
        client = AsyncOpenAI(
            api_key="tenant-test",
            base_url="https://vision.example.test/v1",
            http_client=http,
        )
        monkeypatch.setattr(
            "app.ai.adapters.openai_adapter.build_openai_client",
            lambda api_key, **_kwargs: client if api_key == "tenant-test" else None,
        )
        record = await caller.get(Tenant, 7)
        record.name = "uncommitted"
        await caller.flush()
        service = BusinessVisionService(caller, 7)
        work = service.analyze(
            model_id=13,
            image_bytes=raw.getvalue(),
            mime_type="image/jpeg",
            prompt="business-secret",
        )
        if error:
            with pytest.raises(ProviderError):
                await work
        else:
            response = await work
            assert response.message.content == "private-result"
        assert seen == ["Bearer tenant-test"]
        assert caller.in_transaction()
        async with sessions() as check:
            assert (
                await check.scalar(select(Tenant.name).where(Tenant.id == 7)) == "One"
            )
            counts = await check.execute(
                select(ProviderApiKey.id, ProviderApiKey.usage_count)
            )
            assert dict(counts.all()) == {1: 0, 2: 0 if error else 1}
        queue.assert_called_once()
        queued = queue.call_args.kwargs
        assert queued["call_type"] == "internal_tool"
        assert queued["request_data"]["task"] == "business_vision"
        assert queued["total_tokens"] == (None if error else 15)
        assert queued["billing_context"]["billing_tenant_id"] == queued["tenant_id"]
        for forbidden in (
            "business-secret",
            "private-result",
            "private-image",
            "data:image/",
            "tenant-test",
        ):
            assert forbidden not in repr(queued)


async def test_preflight_reuses_checked_out_connection_and_keeps_local_edits(sessions):
    async with sessions() as caller:
        row = await caller.get(Tenant, 7)
        row.name = "pending"
        await caller.flush()
        row.quota = {"ai_enabled": False}
        checked_out = Mock()
        engine = caller.bind.sync_engine
        event.listen(engine, "checkout", checked_out)
        try:
            options = await BusinessVisionService(
                caller, 7
            ).list_authorized_vision_models()
            assert [option["id"] for option in options] == [13]
            checked_out.assert_not_called()
            assert row.quota == {"ai_enabled": False} and row in caller.dirty
            assert caller.in_transaction()
        finally:
            event.remove(engine, "checkout", checked_out)
        await caller.rollback()
        assert await caller.scalar(select(Tenant.name).where(Tenant.id == 7)) == "One"


@pytest.mark.parametrize("limit, expected", [(1, 1), (None, 2)])
@pytest.mark.parametrize("scope", ["global_shared", "selected_tenants"])
async def test_shared_quota_across_vision_and_regular_chat(
    sessions, monkeypatch, limit, expected, scope
):
    """Behavioral. Real competing SQL transactions and SDK requests, no model evaluation."""
    import asyncio

    from app.ai.gateway import AIGateway
    from app.ai.types import ChatMessage
    from app.tasks.ai import log_ai_call_task

    async with sessions.begin() as db:
        key = await db.get(ProviderApiKey, 2)
        key.usage_limit = limit
        key.scope = scope
        if scope == "global_shared":
            key.owner_tenant_id = None
    monkeypatch.setattr(log_ai_call_task, "delay", Mock())
    monkeypatch.setattr(
        AdapterRegistry, "_adapters", {"openai_compatible": OpenAIAdapter}
    )
    monkeypatch.setattr(ProviderApiKey, "decrypt_key", lambda _self: "offline")
    monkeypatch.setattr(
        UsageRecorder,
        "check_rate_and_quota",
        AsyncMock(return_value=UsageMeteringContext()),
    )
    monkeypatch.setattr(UsageRecorder, "record_usage_and_adjust", AsyncMock())
    first, both = asyncio.Event(), asyncio.Event()
    requests = []

    async def receive(request):
        requests.append(request.url.path)
        first.set()
        if len(requests) == 2:
            both.set()
        try:
            await asyncio.wait_for(both.wait(), timeout=1.0)
        except TimeoutError:
            assert limit == 1
        return httpx.Response(
            200,
            json={
                "id": "offline",
                "object": "chat.completion",
                "created": 1,
                "model": "vision",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 3,
                    "total_tokens": 15,
                },
            },
        )

    raw = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(raw, format="JPEG")
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http,
        sessions() as company,
        sessions() as other,
    ):
        client = AsyncOpenAI(
            api_key="offline",
            base_url="https://vision.example.test/v1",
            http_client=http,
        )
        monkeypatch.setattr(
            "app.ai.adapters.openai_adapter.build_openai_client", lambda **_kw: client
        )
        ordinary = asyncio.create_task(
            AIGateway(other).chat(
                provider_code="provider",
                model="vision",
                tenant_id=8 if scope == "global_shared" else 7,
                messages=[ChatMessage(role="user", content="ping")],
                cache_enabled=False,
                allow_failover=False,
            )
        )
        try:
            await asyncio.wait_for(first.wait(), timeout=3)
            vision = BusinessVisionService(company, 7).analyze(
                model_id=13,
                image_bytes=raw.getvalue(),
                mime_type="image/jpeg",
                prompt="fixture",
            )
            if limit:
                with pytest.raises(ProviderError):
                    await vision
            else:
                await vision
        finally:
            await ordinary
    assert requests == ["/v1/chat/completions"] * expected
    async with sessions() as check:
        assert (await check.get(ProviderApiKey, 2)).usage_count == expected


@pytest.mark.parametrize(
    "change", [{"usage_limit": 0}, {"is_active": False}, {"scope": "admin_only"}]
)
async def test_stale_key_must_not_pass_admission(sessions, change):
    from app.repositories.ai.api_key_repository import ProviderApiKeyRepository

    async with sessions() as consumer:
        stale = await consumer.get(ProviderApiKey, 2)
        async with sessions.begin() as admin:
            current = await admin.get(ProviderApiKey, 2)
            for name, value in change.items():
                setattr(current, name, value)
        async with ProviderApiKeyRepository(consumer).admit(stale) as allowed:
            assert allowed is False


async def test_cancelled_attempt_releases_slot_and_success_needs_commit(sessions):
    import asyncio

    from app.repositories.ai.api_key_repository import ProviderApiKeyRepository

    async with sessions.begin() as db:
        (await db.get(ProviderApiKey, 2)).usage_limit = 1
    async with sessions() as failed, sessions() as successful:
        first = await failed.get(ProviderApiKey, 2)
        with pytest.raises(asyncio.CancelledError):
            async with ProviderApiKeyRepository(failed).admit(first) as allowed:
                assert allowed
                raise asyncio.CancelledError()
        second = await successful.get(ProviderApiKey, 2)
        repo = ProviderApiKeyRepository(successful)
        async with asyncio.timeout(3), repo.admit(second) as allowed:
            assert allowed
            await repo.record_successful_usage(second)
        async with sessions() as observer:
            assert (await observer.get(ProviderApiKey, 2)).usage_count == 0
        await successful.commit()
        async with sessions() as observer:
            assert (await observer.get(ProviderApiKey, 2)).usage_count == 1
