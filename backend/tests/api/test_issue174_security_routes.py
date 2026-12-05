"""Isolated route checks for audit ordering and attachment ticket purpose."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.api.public import attachments as attachment_routes
from app.api.user import attachments as user_attachment_routes
from app.core.deps import get_current_active_tenant_user, get_db
from app.exceptions import BusinessException
from app.middleware.audit_log import AuditLogMiddleware
from app.services.system import operation_log_service
from app.services.tenant.attachment_download_service import AttachmentDownloadService
from app.services.tenant.attachment_service import AttachmentService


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
