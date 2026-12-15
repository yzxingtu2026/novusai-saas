"""Behavioral verification of the user upload route against disposable PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api.user import attachments as api
from app.configs.service import ConfigService
from app.core import database
from app.core.deps import get_current_active_tenant_user
from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.auth.permission import Permission
from app.models.tenant.attachment import Attachment
from app.models.tenant.direct_upload import DirectUpload
from app.models.tenant.tenant import Tenant
from app.models.tenant.tenant_domain import TenantDomain
from app.models.tenant.tenant_plan import TenantPlan, tenant_plan_permissions
from app.services.tenant.attachment_service import AttachmentService
from app.storage import storage_manager
from app.storage.base import StorageConfig

DSN = os.getenv("SAAS_ATTACHMENT_UPLOAD_POSTGRES_DSN")
pytestmark = [
    pytest.mark.behavioral,
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="Disposable attachment PostgreSQL required"),
]


@pytest.fixture
async def upload_postgres(monkeypatch, tmp_path):
    url = make_url(DSN)
    assert (url.drivername, url.host, url.database, url.username) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "saas_attachment_fixture",
        "attachment_fixture",
    )
    assert url.port and not url.query
    schema = f"saas_attachment_{uuid4().hex}"
    engine = create_async_engine(
        url,
        connect_args={"server_settings": {"search_path": schema}},
        poolclass=NullPool,
    )
    tables = [
        Permission.__table__,
        TenantPlan.__table__,
        tenant_plan_permissions,
        Tenant.__table__,
        TenantDomain.__table__,
        Attachment.__table__,
        DirectUpload.__table__,
    ]
    normal_sessions = async_sessionmaker(engine, expire_on_commit=False)
    state = SimpleNamespace(lose_commit_receipt=False)
    storage = tmp_path / "objects"

    class UploadSession(AsyncSession):
        async def commit(self):
            await super().commit()
            if state.lose_commit_receipt:
                state.lose_commit_receipt = False
                raise OperationalError(
                    None, None, ConnectionError("fixture lost commit receipt")
                )

    async def storage_context(_self):
        return "custom", StorageConfig(driver="local", root_path=str(storage)), True

    async def platform_config(_self, _key, default=None):
        return default

    async def tenant_config(_self, _tenant_id, _key, default=None):
        return default

    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(Attachment.metadata.create_all, tables=tables)
            await conn.execute(
                text(
                    "ALTER TABLE attachments ADD CONSTRAINT fixture_unique_name "
                    "UNIQUE (original_name) DEFERRABLE INITIALLY DEFERRED"
                )
            )
        async with normal_sessions.begin() as session:
            plan = TenantPlan(code="upload-fixture", name="Upload fixture")
            session.add(plan)
            await session.flush()
            tenant = Tenant(
                code="upload-fixture", name="Upload fixture", plan_id=plan.id
            )
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        monkeypatch.setattr(
            database,
            "async_session_factory",
            async_sessionmaker(engine, class_=UploadSession, expire_on_commit=False),
        )
        monkeypatch.setattr(
            AttachmentService, "_resolve_storage_context", storage_context
        )
        monkeypatch.setattr(ConfigService, "get_platform_config", platform_config)
        monkeypatch.setattr(ConfigService, "get_tenant_config", tenant_config)

        async def actor():
            return SimpleNamespace(id=31, tenant_id=tenant_id)

        app = FastAPI()

        @app.exception_handler(BusinessException)
        async def business_error(_request, exc):
            return JSONResponse({"code": exc.code}, status_code=exc.status_code)

        app.include_router(api.router)
        app.dependency_overrides[get_current_active_tenant_user] = actor
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(
            transport=transport, base_url="http://fixture.invalid"
        ) as client:
            yield client, normal_sessions, storage, state
    finally:
        async with engine.begin() as conn:
            await conn.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()


async def upload(client, name, body):
    return await client.post(
        "/attachments/upload",
        params={"visibility": "private"},
        files={"file": (name, body, "image/png")},
    )


async def attachments(sessions):
    async with sessions() as db:
        return (await db.scalars(select(Attachment).order_by(Attachment.id))).all()


def objects(storage):
    return {
        path.relative_to(storage).as_posix(): path.read_bytes()
        for path in storage.rglob("*")
        if path.is_file()
    }


async def test_upload_preflight_accepts_both_hash_formats_and_reuses_bytes(
    upload_postgres,
):
    client, sessions, storage, _state = upload_postgres
    body = b"synthetic attachment fixture"
    response = await upload(client, "fixture.png", body)
    assert response.status_code == 200, response.text
    [row] = await attachments(sessions)
    assert response.json()["data"]["attachment"]["id"] == row.id
    assert (storage / row.path).read_bytes() == body
    written = objects(storage)

    digest = sha256(body).hexdigest()
    for pattern in (digest, f"sha256:{digest}"):
        checked = await client.post(
            "/attachments/preflight",
            json={
                "hash": pattern,
                "filename": "fixture.png",
                "size": len(body),
                "visibility": "private",
            },
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["data"]["exists"] is True
        assert checked.json()["data"]["attachment"]["id"] == row.id

    repeat = await upload(client, "same-bytes.png", body)
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["data"]["attachment"]["id"] == row.id
    assert [item.id for item in await attachments(sessions)] == [row.id]
    assert objects(storage) == written


async def test_postgres_rejects_duplicate_name_at_commit_and_compensates_new_object(
    upload_postgres,
):
    client, sessions, storage, _state = upload_postgres
    response = await upload(client, "fixture.png", b"previous upload bytes")
    assert response.status_code == 200, response.text
    [before] = await attachments(sessions)
    written = objects(storage)

    duplicate = await upload(client, "fixture.png", b"new object bytes")
    assert duplicate.status_code == 500

    assert [item.id for item in await attachments(sessions)] == [before.id]
    assert objects(storage) == written


async def test_response_assembly_failure_rolls_back_new_object(
    upload_postgres, monkeypatch
):
    client, sessions, storage, _state = upload_postgres
    body = b"bytes written before building the response"

    def fail_response(*_args, **_kwargs):
        assert body in objects(storage).values()
        raise RuntimeError("fixture response assembly failed")

    with monkeypatch.context() as overrides:
        overrides.setattr(api, "success", fail_response)
        response = await upload(client, "fixture.png", body)
    assert response.status_code == 500
    assert await attachments(sessions) == []
    assert objects(storage) == {}

    repeated = await upload(client, "fixture.png", body)
    assert repeated.status_code == 200, repeated.text
    [row] = await attachments(sessions)
    assert repeated.json()["data"]["attachment"]["id"] == row.id
    assert (storage / row.path).read_bytes() == body


async def test_lost_commit_receipt_keeps_committed_attachment_and_object(
    upload_postgres,
):
    client, sessions, storage, state = upload_postgres
    body = b"persisted despite the missing receipt"
    state.lose_commit_receipt = True
    failed = await upload(client, "fixture.png", body)
    assert failed.status_code == 500
    assert state.lose_commit_receipt is False
    [committed] = await attachments(sessions)
    assert (storage / committed.path).read_bytes() == body

    repeated = await upload(client, "fixture.png", body)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["data"]["attachment"]["id"] == committed.id
    assert [item.id for item in await attachments(sessions)] == [committed.id]


@pytest.mark.parametrize("damage", ["missing", "same_length", "truncated"])
async def test_bad_object_is_replaced_once_and_new_copy_is_reused(
    upload_postgres, damage
):
    client, sessions, storage, _state = upload_postgres
    body = b"fictional-original"
    assert (await upload(client, "initial.png", body)).status_code == 200
    [old] = await attachments(sessions)
    original = storage / old.path
    if damage == "missing":
        original.unlink()
    else:
        original.write_bytes(b"x" * len(body) if damage == "same_length" else body[:4])
    before = objects(storage)
    check = await client.post(
        "/attachments/preflight",
        json={
            "hash": sha256(body).hexdigest(),
            "filename": "retry.png",
            "size": len(body),
            "visibility": "private",
        },
    )
    assert check.status_code == 200 and check.json()["data"]["exists"] is False
    assert (await upload(client, "retry.png", body)).status_code == 200
    first, replacement = await attachments(sessions)
    assert first.path == old.path and replacement.path != first.path
    assert (storage / replacement.path).read_bytes() == body
    assert all(objects(storage)[k] == v for k, v in before.items())
    assert original.exists() == (damage != "missing")
    retry = await upload(client, "again.png", body)
    assert retry.json()["data"]["attachment"]["id"] == replacement.id
    assert [row.id for row in await attachments(sessions)] == [first.id, replacement.id]


async def test_direct_receipts_and_concurrent_quota(upload_postgres, monkeypatch):
    """Two leases compete for the remaining storage, then settle one object twice."""
    client, sessions, storage, _state = upload_postgres
    tag = "FiB4lVuvDL6NJWgFPP5bM4wO9J_V"
    config = StorageConfig(
        "qiniu-kodo", "fixture", "https://fixture.invalid", {"is_private": False}
    )
    size = 70 * 1024 * 1024

    class Provider:
        @classmethod
        def get_supported_visibilities(cls, _config):
            return ("public",)

        def get_base_url(self):
            return config.base_url

        async def create_direct_upload_form(self, path, **kwargs):
            assert kwargs["size"] == size
            await asyncio.sleep(0.15)
            return {
                "upload_url": "https://up-z2.qiniup.com",
                "fields": {"key": path, "token": "fixture"},
                "expires_in": 600,
            }

        async def inspect_direct_upload(self, _path):
            return size, "image/png", tag

    async def context(_self):
        return "platform", config, True

    monkeypatch.setattr(AttachmentService, "_resolve_storage_context", context)
    monkeypatch.setattr(storage_manager, "get_driver_class", lambda _: Provider)
    monkeypatch.setattr(storage_manager, "get_driver", lambda _: Provider())
    async with sessions.begin() as db:
        plan = await db.scalar(select(TenantPlan))
        plan.quota = {"storage_limit_gb": 1}
    # Each request fits by itself. Only one can be reserved.
    async with sessions.begin() as db:
        tenant_id = await db.scalar(select(Tenant.id))
        db.add(
            Attachment(
                tenant_id=tenant_id,
                name="existing.png",
                base_url=config.base_url,
                original_name="existing.png",
                size=1024**3 - size,
                path="platform/test/placeholder.png",
                driver="qiniu-kodo",
                source="tenant_user",
                visibility="public",
                mime_type="image/png",
                hash="b" * 64,
            )
        )
    desc = {
        "filename": "fixture.png",
        "size": size,
        "mime_type": "image/png",
        "etag": tag,
    }
    base = "/attachments/direct-upload/"

    async def init():
        return await client.post(base + "init", json=desc)

    result = await asyncio.gather(init(), init())
    assert sum(res.status_code == 200 for res in result) == 1, [
        r.text[:140] for r in result
    ]
    assert [r.json()["code"] for r in result if r.status_code != 200] == [
        ErrorCode.CONFLICT
    ]
    [ticket] = [res.json()["data"] for res in result if res.status_code == 200]
    async with sessions() as db:
        assert (await db.scalars(select(DirectUpload.upload_id))).all() == [
            ticket["upload_id"]
        ]

    async def complete():
        return await client.post(
            base + "complete", json={"upload_id": ticket["upload_id"]}
        )

    first, again = await asyncio.gather(complete(), complete())
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    original, created = await attachments(sessions)
    assert (
        created.id
        == first.json()["data"]["attachment"]["id"]
        == again.json()["data"]["attachment"]["id"]
    )
    assert created.size + original.size == 1024**3
    assert created.hash == "qetag:" + tag
    assert not objects(storage)
    reused = await init()
    assert reused.json()["data"]["attachment"]["id"] == created.id
