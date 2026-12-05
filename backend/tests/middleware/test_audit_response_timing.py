"""Behavioral controls for audit timing and response forwarding."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.types import Message, Receive, Scope, Send

from app.middleware.audit_log import AuditLogMiddleware
from app.rbac.decorators import permission_action
from app.services.system import operation_log_service

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]

TRACE_ID = "ordinary-audit-timing-fixture"
FIXTURE_PATH = "/private-fixture-record"
STATUS = 204


async def _empty_write(_scope: Scope, _receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": STATUS, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def _receive() -> Message:
    return {"type": "http.request", "body": b""}


def _scope() -> Scope:
    return {
        "type": "http",
        "method": "DELETE",
        "path": FIXTURE_PATH,
        "headers": [],
        "state": {"trace_id": TRACE_ID},
    }


@pytest.mark.parametrize("blocked_at", ["identity", "write"])
async def test_response_budget_includes_preparation_and_cancellation_cleanup(
    monkeypatch: pytest.MonkeyPatch, blocked_at: str
) -> None:
    request = AuditLogMiddleware(_empty_write)
    cancelled = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()
    sent: list[Message] = []

    async def blocked() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
            await release_cleanup.wait()
            cleanup_finished.set()

    async def get_identity(_scope: Scope) -> None:
        await blocked()

    async def send(message: Message) -> None:
        sent.append(message)

    log = Mock()
    factory = Mock(side_effect=lambda **_kwargs: asyncio.create_task(blocked()))
    monkeypatch.setattr(operation_log_service, "create_log_async", factory)
    monkeypatch.setattr("app.middleware.audit_log.get_logger", lambda _name: log)
    monkeypatch.setattr("app.middleware.audit_log._AUDIT_WAIT_TIMEOUT", 0.05)
    monkeypatch.setattr("app.middleware.audit_log._AUDIT_IDENTITY_TIMEOUT", 1)
    if blocked_at == "identity":
        monkeypatch.setattr(request, "_get_user_info", get_identity)

    try:
        await asyncio.wait_for(request(_scope(), _receive, send), timeout=1)
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        assert [message["type"] for message in sent] == [
            "http.response.start",
            "http.response.body",
        ]
        assert sent[0]["status"] == STATUS
        assert not cleanup_finished.is_set()
        assert factory.call_count == (1 if blocked_at == "write" else 0)
        log.warning.assert_called_once_with(
            "Operation audit wait expired trace_id={}", TRACE_ID
        )
    finally:
        release_cleanup.set()
        await asyncio.wait_for(cleanup_finished.wait(), timeout=1)


async def test_request_cancelled_during_audit_only_starts_one_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    jobs: list[asyncio.Task[None]] = []
    sent: list[Message] = []

    async def write() -> None:
        started.set()
        await asyncio.Event().wait()

    def schedule(**kwargs) -> asyncio.Task[None]:
        assert kwargs["trace_id"] == TRACE_ID
        job = asyncio.create_task(write())
        jobs.append(job)
        return job

    async def send(message: Message) -> None:
        sent.append(message)

    monkeypatch.setattr(operation_log_service, "create_log_async", schedule)
    request = asyncio.create_task(
        AuditLogMiddleware(_empty_write)(_scope(), _receive, send)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        request.cancel("fixture request cancelled")
        with pytest.raises(asyncio.CancelledError) as failure:
            await request
        assert failure.value.args == ("fixture request cancelled",)
        assert len(jobs) == 1
        assert sent == []
    finally:
        if not request.done():
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


@pytest.mark.parametrize(
    "mode", ["read-post", "failed-post", "json-stream", "sse", "file"]
)
async def test_response_start_is_immediate_for_reads_errors_and_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str
) -> None:
    events: list[str] = []
    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)
    router = APIRouter()
    payload = b'{"code":0,"message":"fixture result"}'
    fixture_file = tmp_path / "fixture.json"
    fixture_file.write_bytes(payload)

    @router.post("/search")
    @permission_action("search", "action.audit_fixture.search", auto_check=False)
    async def search():
        return JSONResponse({"code": 0, "message": "fixture result"})

    @router.post("/operation")
    async def operation():
        if mode == "failed-post":
            return JSONResponse({"code": 4220}, status_code=422)
        if mode == "file":
            return FileResponse(fixture_file, media_type="application/json")

        async def stream():
            assert events == ["start"]
            yield payload

        media_type = "text/event-stream" if mode == "sse" else "application/json"
        return StreamingResponse(stream(), media_type=media_type)

    monkeypatch.setattr(search, "_permission_resource", "audit_fixture", raising=False)
    app.include_router(router, prefix="/fixture")
    recorded = Mock(side_effect=lambda **_kwargs: events.append("audit"))
    monkeypatch.setattr(operation_log_service, "create_log_async", recorded)

    async def observe_response(scope: Scope, receive: Receive, send: Send) -> None:
        async def observe_start(message: Message) -> None:
            if message["type"] == "http.response.start":
                events.append("start")
            await send(message)

        await app(scope, receive, observe_start)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=observe_response),
        base_url="http://fixture.test",
    ) as client:
        route = "/fixture/search" if mode == "read-post" else "/fixture/operation"
        response = await client.post(route, json={})

    assert events == ["start", "audit"]
    assert response.status_code == (422 if mode == "failed-post" else 200)
    if mode == "read-post":
        assert recorded.call_args.kwargs["action"] == "search"
    if mode in {"file", "sse"}:
        assert response.content == payload
        assert recorded.call_args.kwargs["response_message"] is None
