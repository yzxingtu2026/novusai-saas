"""Isolated route checks for audit ordering and attachment ticket purpose."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.public import attachments as attachment_routes
from app.api.shared._attachment_helpers import (
    can_preview_private_attachment,
    with_attachment_preview_url,
)
from app.api.user import attachments as user_attachment_routes
from app.core.deps import get_current_active_tenant_user, get_db
from app.enums.attachment import AttachmentVisibility
from app.exceptions import BusinessException
from app.middleware.audit_log import AuditLogMiddleware
from app.models.tenant.attachment import Attachment
from app.rbac.services.permission_service import PermissionService
from app.services.common.file_validator import FileValidationResult
from app.services.system import operation_log_service
from app.services.tenant.attachment_download_service import AttachmentDownloadService
from app.services.tenant.attachment_service import AttachmentService
from app.storage import StorageConfig


@pytest.mark.asyncio
async def test_json_write_waits_for_audit_before_real_route_response(
    monkeypatch,
) -> None:
    events: list[str] = []
    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)

    @app.post("/change")
    async def change() -> dict[str, object]:
        events.append("route")
        return {"code": 0, "message": "ok"}

    async def write_audit() -> None:
        await asyncio.sleep(0.01)
        events.append("audit")

    monkeypatch.setattr(
        operation_log_service,
        "create_log_async",
        lambda **_kwargs: asyncio.create_task(write_audit()),
    )

    async def capture(scope, receive, send):
        async def captured_send(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)

        await app(scope, receive, captured_send)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=capture), base_url="http://testserver"
    ) as client:
        response = await client.post("/change", json={"value": 1})

    assert response.status_code == 200
    assert events == ["route", "audit", "response"]


@pytest.mark.asyncio
async def test_audit_failure_preserves_real_route_response(monkeypatch) -> None:
    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)

    @app.post("/change")
    async def change() -> dict[str, object]:
        return {"code": 0, "message": "saved"}

    async def failed_audit() -> None:
        raise RuntimeError("fixture failure")

    monkeypatch.setattr(
        operation_log_service,
        "create_log_async",
        lambda **_kwargs: asyncio.create_task(failed_audit()),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/change", json={"value": 1})

    assert response.status_code == 200
    assert response.json()["message"] == "saved"


@pytest.mark.asyncio
async def test_streaming_write_starts_before_audit_completes(monkeypatch) -> None:
    events: list[str] = []
    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)

    @app.post("/stream")
    async def stream() -> StreamingResponse:
        async def chunks():
            yield b"one\n"
            yield b"two\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    async def write_audit() -> None:
        events.append("audit")

    monkeypatch.setattr(
        operation_log_service,
        "create_log_async",
        lambda **_kwargs: asyncio.create_task(write_audit()),
    )

    async def capture(scope, receive, send):
        async def captured_send(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)

        await app(scope, receive, captured_send)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=capture), base_url="http://testserver"
    ) as client:
        response = await client.post("/stream", json={})

    await asyncio.sleep(0)
    assert response.content == b"one\ntwo\n"
    assert events.index("response") < events.index("audit")


@pytest.mark.asyncio
async def test_download_write_is_delivered_before_audit_completes(monkeypatch) -> None:
    events: list[str] = []
    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)

    @app.post("/download")
    async def download() -> Response:
        return Response(
            content=b"file",
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="demo.bin"'},
        )

    async def write_audit() -> None:
        events.append("audit")

    monkeypatch.setattr(
        operation_log_service,
        "create_log_async",
        lambda **_kwargs: asyncio.create_task(write_audit()),
    )

    async def capture(scope, receive, send):
        async def captured_send(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)

        await app(scope, receive, captured_send)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=capture), base_url="http://testserver"
    ) as client:
        response = await client.post("/download", json={})

    await asyncio.sleep(0)
    assert response.content == b"file"
    assert events.index("response") < events.index("audit")


@pytest.mark.asyncio
async def test_private_ticket_purpose_is_checked_by_public_access_route(
    monkeypatch,
) -> None:
    attachment = SimpleNamespace(
        id=174, tenant_id=9, visibility="private", driver="local", size=3
    )
    service = AttachmentDownloadService(AsyncMock())
    preview_token = service.create_access_token(attachment, expires=300, preview=True)
    download_token = service.create_access_token(attachment, expires=300, preview=False)

    async def get_attachment(_self, _attachment_id):
        return attachment

    monkeypatch.setattr(AttachmentDownloadService, "get_attachment", get_attachment)
    monkeypatch.setattr(AttachmentDownloadService, "record_download", AsyncMock())
    monkeypatch.setattr(
        AttachmentDownloadService,
        "get_download_response",
        AsyncMock(return_value=Response(content=b"ok")),
    )

    app = FastAPI()
    app.include_router(attachment_routes.router, prefix="/api/public")

    async def db_override():
        yield AsyncMock()

    app.dependency_overrides[get_db] = db_override

    @app.exception_handler(BusinessException)
    async def business_error(_request, _error):
        return JSONResponse({"error": "ticket purpose"}, status_code=403)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        preview = await client.get(
            "/api/public/attachments/174/access",
            params={"preview": "true", "token": preview_token},
        )
        wrong_purpose = await client.get(
            "/api/public/attachments/174/access",
            params={"token": preview_token},
        )
        download = await client.get(
            "/api/public/attachments/174/access",
            params={"token": download_token},
        )

    assert preview.status_code == 200
    assert wrong_purpose.status_code == 403
    assert download.status_code == 200


@pytest.mark.behavioral
@pytest.mark.parametrize("tenant_admin", [False, True], ids=["admin", "tenant"])
@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        ("attachment:preview_url", True),
        ("attachment:preview", True),
        ("attachment:list", False),
    ],
)
async def test_attachment_projection_preserves_authorized_private_previews(
    monkeypatch, tenant_admin, permission, expected
) -> None:
    actor = SimpleNamespace(id=9, tenant_id=3)
    method = "get_tenant_admin_permissions" if tenant_admin else "get_admin_permissions"
    get_codes = AsyncMock(return_value={permission})
    monkeypatch.setattr(PermissionService, method, get_codes)

    allowed = await can_preview_private_attachment(
        AsyncMock(), actor, tenant_admin=tenant_admin
    )
    private = with_attachment_preview_url(
        {"id": 1, "visibility": "private"}, tenant_id=3, can_preview_private=allowed
    )
    public = with_attachment_preview_url(
        {"id": 2, "visibility": "public"}, tenant_id=3, can_preview_private=allowed
    )

    get_codes.assert_awaited_once_with(actor)
    assert (private["preview_url"] is not None) is expected
    assert public["preview_url"].startswith("/api/public/attachments/2/image?")


@pytest.mark.asyncio
async def test_user_preflight_does_not_return_another_users_private_ticket(
    monkeypatch,
) -> None:
    foreign_attachment = SimpleNamespace(
        visibility="private", source="tenant_user", uploader_id=99
    )
    monkeypatch.setattr(
        AttachmentService,
        "preflight_check",
        AsyncMock(
            return_value={
                "exists": True,
                "attachment": foreign_attachment,
                "url": "/api/public/attachments/3/access?token=secret",
                "used_bytes": 100,
            }
        ),
    )
    app = FastAPI()
    app.include_router(user_attachment_routes.router, prefix="/api/user")

    async def db_override():
        yield AsyncMock()

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_active_tenant_user] = lambda: SimpleNamespace(
        id=7, tenant_id=3
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/api/user/attachments/preflight",
            json={"hash": "a" * 64, "filename": "same.txt", "size": 3},
        )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "exists": False,
        "attachment": None,
        "url": None,
        "used_bytes": None,
    }


@pytest.mark.behavioral
async def test_user_preflight_selects_own_attachment_from_historical_duplicates(
    monkeypatch,
    tmp_path,
    request,
) -> None:
    digest = "a" * 64
    # Execute the real repository SQL against committed, deliberately duplicated rows.
    engine = create_engine("sqlite://")
    request.addfinalizer(engine.dispose)
    Attachment.__table__.create(engine)
    rows = (
        (1, 3, "tenant_user", 99, "private", False),
        (2, 3, "tenant_admin", 7, "private", False),
        (3, 100, "tenant_user", 7, "private", False),
        (4, 3, "tenant_user", 7, "private", True),
        (5, 3, "tenant_user", 7, "private", False),
        (6, 3, "tenant_user", 7, "private", False),
        (7, 3, "tenant_user", 99, "public", False),
        (8, 3, "tenant_user", 7, "public", False),
    )
    with Session(engine) as db:
        db.add_all(
            [
                Attachment(
                    id=id_,
                    tenant_id=tenant,
                    source=source,
                    uploader_id=user,
                    visibility=visibility,
                    is_deleted=deleted,
                    driver="local",
                    size=3,
                    path=f"owner/{id_}.png",
                    hash=digest,
                    name=f"{id_}.png",
                    original_name=f"{id_}.png",
                    mime_type="image/png",
                    base_url="",
                )
                for id_, tenant, source, user, visibility, deleted in rows
            ]
        )
        db.commit()

        monkeypatch.setattr(AttachmentService, "_ensure_upload_enabled", AsyncMock())
        monkeypatch.setattr(
            AttachmentService,
            "_resolve_storage_context",
            AsyncMock(
                return_value=(
                    "platform",
                    StorageConfig(driver="local", root_path=str(tmp_path)),
                    False,
                )
            ),
        )
        quota = AsyncMock()
        monkeypatch.setattr(AttachmentService, "_check_quota", quota)
        from app.services.common.file_validator import FileValidator

        monkeypatch.setattr(
            FileValidator,
            "validate_for_tenant",
            AsyncMock(return_value=FileValidationResult.ok()),
        )
        app = FastAPI()
        app.include_router(user_attachment_routes.router, prefix="/api/user")
        async_db = SimpleNamespace(execute=AsyncMock(side_effect=db.execute))
        app.dependency_overrides[get_db] = lambda: async_db
        user = SimpleNamespace(id=7, tenant_id=3)
        app.dependency_overrides[get_current_active_tenant_user] = lambda: user

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            payload = {"hash": digest, "filename": "fixture.png", "size": 3}
            own = await client.post("/api/user/attachments/preflight", json=payload)
            assert own.status_code == 200
            own_data = own.json()["data"]
            assert own_data["exists"] is True
            assert own_data["attachment"]["id"] == 5
            assert own_data["attachment"]["preview_url"].startswith(
                "/api/public/attachments/5/image?"
            )
            shared = await client.post(
                "/api/user/attachments/preflight",
                json={**payload, "visibility": AttachmentVisibility.PUBLIC.value},
            )
            assert shared.status_code == 200
            assert shared.json()["data"]["attachment"]["id"] == 7

            user.id = 99
            other_own = await client.post(
                "/api/user/attachments/preflight", json=payload
            )
            assert other_own.status_code == 200
            assert other_own.json()["data"]["attachment"]["id"] == 1

            user.id = 55
            unseen = await client.post("/api/user/attachments/preflight", json=payload)
            assert unseen.status_code == 200
            assert unseen.json()["data"] == {
                "exists": False,
                "attachment": None,
                "url": None,
                "used_bytes": None,
            }
            quota.assert_awaited_once_with(3)
