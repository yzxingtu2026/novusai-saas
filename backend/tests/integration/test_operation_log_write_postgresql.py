"""Behavioral audit regressions using real transactions in a disposable database."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import Boolean, Column, MetaData, String, Table, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema
from starlette.types import Message

from app.core import database
from app.core.deps import get_db
from app.core.logging import get_logger
from app.core.response import created
from app.middleware.audit_log import AuditLogMiddleware
from app.middleware.trace import TraceIdMiddleware
from app.models.system.operation_log import OperationLog
from app.models.tenant.tenant import Tenant
from app.models.tenant.tenant_plan import TenantPlan
from app.services.system.operation_log_service_parts import async_writer
from app.services.system.trace_lookup_service import TraceLookupService

DSN = os.getenv("SAAS_OPERATION_AUDIT_POSTGRES_DSN")
pytestmark = [
    pytest.mark.behavioral,
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="Disposable audit-write PostgreSQL required"),
]

PATH = "/api/tenant/audit-fixture/approve"
TRACE_ID = "saas-audit-write-fixture"
SECRET = "fictional-write-fixture-secret"
BUSINESS = Table(
    "audit_business_fixture",
    MetaData(),
    Column("trace_id", String, primary_key=True),
    Column("approved", Boolean, nullable=False),
)


@pytest.fixture
async def fixture_database() -> AsyncIterator:
    url = make_url(DSN)
    assert (url.drivername, url.host, url.database, url.username) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "saas_audit_durability_fixture",
        "audit_fixture",
    )
    assert url.port and not url.query

    schema = f"saas_audit_{uuid4().hex}"
    engine = create_async_engine(
        url,
        connect_args={"server_settings": {"search_path": schema}},
        poolclass=NullPool,
    )
    tables = [TenantPlan.__table__, Tenant.__table__, OperationLog.__table__]
    try:
        async with engine.begin() as session:
            await session.execute(CreateSchema(schema))
            await session.run_sync(OperationLog.metadata.create_all, tables=tables)
            await session.run_sync(BUSINESS.create)
        yield engine
    finally:
        async with engine.begin() as session:
            await session.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()


@pytest.mark.parametrize(
    ("fault", "expected_attempts", "expected_records"),
    [
        ("healthy", 1, 1),
        ("serialization", 2, 1),
        ("flush-timeout", 2, 1),
        ("exhausted", 2, 0),
        ("lost-commit-ack", 1, 1),
        ("cancelled", 1, 0),
    ],
)
async def test_write_acknowledgement_follows_business_and_audit_transactions(
    fixture_database,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fault: str,
    expected_attempts: int,
    expected_records: int,
) -> None:
    sessions = async_sessionmaker(fixture_database, expire_on_commit=False)
    attempts = 0
    audit_started = asyncio.Event()

    class AuditSession(AsyncSession):
        def __init__(self, **kwargs) -> None:
            nonlocal attempts
            super().__init__(**kwargs)
            attempts += 1

        async def flush(self, objects=None) -> None:
            if fault == "flush-timeout" and attempts == 1:
                await asyncio.Event().wait()
            await super().flush(objects)

        async def commit(self) -> None:
            if fault == "cancelled":
                audit_started.set()
                await asyncio.Event().wait()
            if fault == "exhausted" or (fault == "serialization" and attempts == 1):
                await self.execute(
                    text(
                        "DO $$ BEGIN RAISE EXCEPTION 'fictional-driver-detail' "
                        "USING ERRCODE = '40001'; END $$"
                    )
                )
            await super().commit()
            if fault == "lost-commit-ack":
                raise OperationalError(
                    "fictional-sql",
                    (SECRET,),
                    ConnectionError("fictional-driver-detail"),
                )

    monkeypatch.setattr(database, "async_session_factory", sessions)
    monkeypatch.setattr(
        async_writer,
        "async_session_factory",
        async_sessionmaker(fixture_database, class_=AuditSession),
    )
    if fault == "flush-timeout":
        monkeypatch.setattr(async_writer, "_WRITE_ATTEMPT_TIMEOUT", 0.3)

    app = FastAPI()
    app.add_middleware(AuditLogMiddleware)
    app.add_middleware(TraceIdMiddleware)

    @app.post(PATH, status_code=201)
    async def approve(db: AsyncSession = Depends(get_db)):
        await db.execute(BUSINESS.insert().values(trace_id=TRACE_ID, approved=True))
        return created(data={"approved": True})

    async def readback() -> tuple[list[bool], list[OperationLog]]:
        async with sessions() as db:
            approved = list((await db.scalars(select(BUSINESS.c.approved))).all())
            logs = list(
                (
                    await db.scalars(
                        select(OperationLog).where(OperationLog.trace_id == TRACE_ID)
                    )
                ).all()
            )
        return approved, logs

    sent: list[Message] = []
    at_response_start: list[tuple[list[bool], list[OperationLog]]] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            at_response_start.append(await readback())
        sent.append(message)

    async def receive() -> Message:
        return {
            "type": "http.request",
            "body": json.dumps({"password": SECRET, "action": "approve"}).encode(),
        }

    scope = {
        "type": "http",
        "http_version": "1.1",
        "scheme": "http",
        "path": PATH,
        "method": "POST",
        "headers": [
            (b"x-trace-id", TRACE_ID.encode()),
            (b"content-type", b"application/json"),
        ],
        "query_string": b"",
    }
    logger = get_logger(__name__)
    diagnostics = tmp_path / "error.log"
    sink = logger.add(diagnostics, format="[trace_id={extra[trace_id]}] {message}")
    try:
        if fault == "cancelled":
            existing_writes = set(async_writer._active_writes)
            running = asyncio.create_task(app(scope, receive, send))
            try:
                await asyncio.wait_for(audit_started.wait(), timeout=3)
            finally:
                running.cancel()
                await running
                await asyncio.wait_for(
                    asyncio.gather(
                        *(async_writer._active_writes - existing_writes),
                        return_exceptions=True,
                    ),
                    timeout=3,
                )
        else:
            await app(scope, receive, send)
    finally:
        logger.remove(sink)

    assert attempts == expected_attempts
    if fault == "cancelled":
        assert sent == []
        assert at_response_start == []
        approved, logs = await readback()
    else:
        start, body = sent
        assert start["status"] == 201
        assert (b"x-trace-id", TRACE_ID.encode()) in start["headers"]
        assert json.loads(body["body"])["data"] == {"approved": True}
        [(approved, logs)] = at_response_start
    assert approved == [True]
    assert len(logs) == expected_records
    if logs:
        [row] = logs
        assert (row.method, row.path, row.status_code, row.response_code) == (
            "POST",
            PATH,
            201,
            0,
        )
        assert row.request_body == {"password": "***", "action": "approve"}

    result = await TraceLookupService(log_dir=tmp_path).lookup(
        TRACE_ID, source="logs", context=0
    )
    captured = diagnostics.read_text(encoding="utf-8")
    if expected_attempts == 2:
        assert "Retrying operation audit" in captured
    if fault in {"exhausted", "lost-commit-ack", "cancelled"}:
        assert result.summary["log_matches"] >= 1
        assert "phase=commit" in captured
    assert SECRET not in captured
    assert "fictional-driver-detail" not in captured
    assert "fictional-sql" not in captured
