"""HTTP attachment responses describe records committed by that request."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.admin import attachments as admin_api
from app.api.tenant import attachments as tenant_api
from app.api.user import attachments as user_api
from app.core.deps import (
    get_current_active_admin,
    get_current_active_tenant_admin,
    get_current_active_tenant_user,
    get_db,
)
from app.services.common.attachment_upload_transaction import current_upload_transaction


def _attachment(identifier: int, filename: str):
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=identifier,
        tenant_id=1,
        name=filename,
        original_name=filename,
        path=f"new/{identifier}",
        size=1,
        hash=str(identifier),
        mime_type="text/plain",
        extension="txt",
        visibility="public",
        driver="local",
        base_url="",
        status="active",
        source="tenant_admin",
        uploader_id=1,
        business_type=None,
        business_id=None,
        meta={},
        created_at=now,
        updated_at=now,
    )


class _Session:
    def __init__(self, saved: dict[str, int]):
        self.saved = saved
        self.pending: dict[str, int] = {}
        self.committed = False
        self.info = {}
        self.root = None

    def get_transaction(self):
        return self.root

    def in_nested_transaction(self):
        return False

    async def begin(self):
        self.root = object()
        return self.root

    async def flush(self):
        pass

    async def commit(self):
        self.saved.update(self.pending)
        self.committed = True
        self.root = None

    async def rollback(self):
        self.pending.clear()
        self.root = None


def _app(router, request_db):
    app = FastAPI()

    @app.middleware("http")
    async def permissions(request, call_next):
        request.state.user_permissions = {"*"}
        return await call_next(request)

    app.include_router(router)

    async def override_db():
        yield request_db

    async def override_identity():
        return SimpleNamespace(id=1, tenant_id=1, is_active=True, is_super=True)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_active_admin] = override_identity
    app.dependency_overrides[get_current_active_tenant_admin] = override_identity
    app.dependency_overrides[get_current_active_tenant_user] = override_identity
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "router"),
    [
        (admin_api, admin_api.AdminAttachmentController.get_router()),
        (tenant_api, tenant_api.TenantAttachmentController.get_router()),
        (user_api, user_api.router),
    ],
)
async def test_single_upload_http_success_is_committed(monkeypatch, module, router):
    saved: dict[str, int] = {}
    request_db = _Session(saved)

    async def upload_file(self, **kwargs):
        filename = kwargs["filename"]
        self.db.pending[filename] = 11
        return {
            "attachment": _attachment(11, filename),
            "url": "/file/11",
            "used_bytes": 1,
        }

    service = (
        admin_api.AdminAttachmentService
        if module is admin_api
        else tenant_api.AttachmentService
    )
    monkeypatch.setattr(service, "upload_file", upload_file)
    app = _app(router, request_db)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/attachments/upload",
            data={"visibility": "public"},
            files={"file": ("first.txt", b"a", "text/plain")},
        )
    assert response.status_code == 200
    assert response.json()["data"]["attachment"]["id"] == 11
    assert saved == {"first.txt": 11}
    assert request_db.committed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "router"),
    [
        (admin_api, admin_api.AdminAttachmentController.get_router()),
        (tenant_api, tenant_api.TenantAttachmentController.get_router()),
        (user_api, user_api.router),
    ],
)
async def test_http_response_construction_failure_compensates_new_object(
    monkeypatch, module, router
):
    saved: dict[str, int] = {}
    request_db = _Session(saved)
    driver = SimpleNamespace(delete=AsyncMock())

    async def upload_file(self, **kwargs):
        self.db.pending[kwargs["filename"]] = 11
        current_upload_transaction(request_db).track_object(driver, "new/11")
        return {
            "attachment": SimpleNamespace(id=11),
            "url": "/file/11",
            "used_bytes": 1,
        }

    service = (
        admin_api.AdminAttachmentService
        if module is admin_api
        else tenant_api.AttachmentService
    )
    monkeypatch.setattr(service, "upload_file", upload_file)
    app = _app(router, request_db)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/attachments/upload",
            data={"visibility": "public"},
            files={"file": ("bad.txt", b"a", "text/plain")},
        )
    assert response.status_code == 500
    assert not saved
    assert not request_db.committed
    driver.delete.assert_awaited_once_with("new/11")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "router"),
    [
        (admin_api, admin_api.AdminAttachmentController.get_router()),
        (tenant_api, tenant_api.TenantAttachmentController.get_router()),
    ],
)
async def test_mixed_batch_reports_only_committed_items(monkeypatch, module, router):
    saved: dict[str, int] = {}
    sessions: list[_Session] = []

    @asynccontextmanager
    async def item_session():
        db = _Session(saved)
        sessions.append(db)
        yield db

    class FakeService:
        def __init__(self, db, *_args):
            self.db = db

        async def upload_file(self, **kwargs):
            filename = kwargs["filename"]
            if filename == "middle.txt":
                raise ValueError("fixture failure")
            identifier = 1 if filename == "first.txt" else 3
            self.db.pending[filename] = identifier
            return {
                "attachment": _attachment(identifier, filename),
                "url": f"/file/{identifier}",
                "used_bytes": len(saved) + 1,
            }

        async def get_used_storage_bytes(self):
            return len(saved)

    monkeypatch.setattr(module, "async_session_factory", item_session)
    monkeypatch.setattr(
        module,
        "AdminAttachmentService" if module is admin_api else "AttachmentService",
        FakeService,
    )
    app = _app(router, _Session(saved))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/attachments/batch-upload",
            data={"visibility": "public"},
            files=[
                ("files", ("first.txt", b"a", "text/plain")),
                ("files", ("middle.txt", b"b", "text/plain")),
                ("files", ("last.txt", b"c", "text/plain")),
            ],
        )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success_count"] == 2
    assert data["failure_count"] == 1
    assert [item["success"] for item in data["items"]] == [True, False, True]
    assert saved == {"first.txt": 1, "last.txt": 3}
    assert [session.committed for session in sessions] == [True, False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "router"),
    [
        (admin_api, admin_api.AdminAttachmentController.get_router()),
        (tenant_api, tenant_api.TenantAttachmentController.get_router()),
    ],
)
async def test_chunk_completion_http_success_is_committed(monkeypatch, module, router):
    saved: dict[str, int] = {}
    request_db = _Session(saved)

    async def complete_chunk_upload(self, upload_id):
        assert upload_id == "upload-1"
        self.db.pending["merged.txt"] = 12
        return {
            "attachment": _attachment(12, "merged.txt"),
            "url": "/file/12",
            "used_bytes": 1,
        }

    service = (
        admin_api.AdminAttachmentService
        if module is admin_api
        else tenant_api.AttachmentService
    )
    monkeypatch.setattr(service, "complete_chunk_upload", complete_chunk_upload)
    app = _app(router, request_db)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/attachments/chunk/upload-1/complete")
    assert response.status_code == 200
    assert response.json()["data"]["attachment"]["id"] == 12
    assert saved == {"merged.txt": 12}
    assert request_db.committed
