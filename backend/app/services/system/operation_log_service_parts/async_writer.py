"""Async writer helpers for operation logs."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.identity_snapshot import load_identity_snapshot
from app.core.logging import LoggerMixin
from app.enums.log import UserTypeEnum

from .payloads import build_operation_log_payload, clone_operation_log_payload


class _ModuleLogger(LoggerMixin):
    """operation_log_service module logger."""


_module_logger = _ModuleLogger()
_active_writes: set[asyncio.Task[None]] = set()
_WRITE_ATTEMPTS = 2
_WRITE_ATTEMPT_TIMEOUT = 0.7
_WRITE_RETRY_DELAY = 0.05
_TRANSACTION_ABORTED = {"40001", "40P01"}


def _can_retry(exc: Exception, phase: str) -> bool:
    if phase == "committed":
        return False
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(
            exc.orig, "pgcode", None
        )
        if sqlstate in _TRANSACTION_ABORTED:
            return True
        if phase == "writing":
            return bool(
                exc.connection_invalidated
                or sqlstate in {"55P03", "57014", "57P01", "57P02", "57P03", "53300"}
                or (isinstance(sqlstate, str) and sqlstate.startswith("08"))
                or (sqlstate is None and isinstance(exc, OperationalError))
            )
    return phase == "writing" and isinstance(
        exc, (asyncio.TimeoutError, ConnectionError, PoolTimeoutError)
    )


async def _fetch_user_info(
    db: AsyncSession,
    user_type: str | None,
    user_id: int | None,
) -> dict[str, str | None] | None:
    if not user_type or not user_id:
        return None

    try:
        if user_type == UserTypeEnum.ADMIN.value:
            from app.models import Admin

            row = (
                await db.execute(
                    select(Admin.username, Admin.nickname).where(Admin.id == user_id)
                )
            ).first()
            if row:
                return {"username": row[0], "nickname": row[1]}

        if user_type == UserTypeEnum.TENANT_ADMIN.value:
            from app.models import TenantAdmin

            row = (
                await db.execute(
                    select(TenantAdmin.username, TenantAdmin.nickname).where(
                        TenantAdmin.id == user_id
                    )
                )
            ).first()
            if row:
                return {"username": row[0], "nickname": row[1]}

        if user_type == UserTypeEnum.TENANT_USER.value:
            from app.models import TenantUser

            row = (
                await db.execute(
                    select(TenantUser.username, TenantUser.nickname).where(
                        TenantUser.id == user_id
                    )
                )
            ).first()
            if row:
                return {"username": row[0], "nickname": row[1]}
    except (DBAPIError, PoolTimeoutError, ConnectionError):
        # Keep the original transaction failure available for retry classification.
        raise
    except Exception:
        _module_logger.logger.debug(
            "Failed to resolve user info for {}:{}",
            user_type,
            user_id,
        )

    return None


async def _write_log_async(log_data: dict[str, Any]) -> None:
    phase = "writing"

    async def attempt_write() -> None:
        nonlocal phase
        payload = clone_operation_log_payload(log_data)
        async with async_session_factory() as db:
            if not payload.get("identity_snapshot"):
                snapshot = await load_identity_snapshot(
                    db,
                    user_type=payload.get("user_type"),
                    user_id=payload.get("user_id"),
                    tenant_id=payload.get("tenant_id"),
                    fallback_username=payload.get("username"),
                    fallback_nickname=payload.get("nickname"),
                )
                if snapshot:
                    payload["identity_snapshot"] = snapshot
                    payload["username"] = payload.get("username") or snapshot.get(
                        "username"
                    )
                    payload["nickname"] = payload.get("nickname") or snapshot.get(
                        "nickname"
                    )

            if (
                not payload.get("username") or not payload.get("nickname")
            ) and payload.get("user_id"):
                user_info = await _fetch_user_info(
                    db,
                    user_type=payload.get("user_type"),
                    user_id=payload.get("user_id"),
                )
                if user_info:
                    if not payload.get("username") and user_info.get("username"):
                        payload["username"] = user_info["username"]
                    if not payload.get("nickname") and user_info.get("nickname"):
                        payload["nickname"] = user_info["nickname"]

            from app.services.system.operation_log_service import OperationLogService

            service = OperationLogService(db)
            await service.create_log(**payload)
            phase = "commit"
            await db.commit()
            phase = "committed"

    trace_id = log_data.get("trace_id")
    logger = _module_logger.logger
    for attempt in range(1, _WRITE_ATTEMPTS + 1):
        phase = "writing"
        try:
            await asyncio.wait_for(attempt_write(), timeout=_WRITE_ATTEMPT_TIMEOUT)
            return
        except asyncio.CancelledError:
            logger.warning(
                "Operation audit cancelled trace_id={} phase={} attempt={}",
                trace_id,
                phase,
                attempt,
            )
            raise
        except Exception as exc:
            if attempt < _WRITE_ATTEMPTS and _can_retry(exc, phase):
                logger.warning(
                    "Retrying operation audit trace_id={} phase={} attempt={} error_type={}",
                    trace_id,
                    phase,
                    attempt,
                    type(exc).__name__,
                )
                await asyncio.sleep(_WRITE_RETRY_DELAY)
                continue

            if phase == "committed":
                logger.warning(
                    "Operation audit cleanup failed trace_id={} error_type={}",
                    trace_id,
                    type(exc).__name__,
                )
            else:
                # An interrupted COMMIT may have succeeded. Do not insert another row.
                logger.error(
                    "Operation audit stopped trace_id={} phase={} attempts={} error_type={}",
                    trace_id,
                    phase,
                    attempt,
                    type(exc).__name__,
                )
            return


def create_log_async(
    tenant_id: int | None,
    user_type: str,
    user_id: int | None,
    username: str | None,
    module: str | None,
    action: str | None,
    resource: str | None,
    method: str,
    path: str,
    query_params: dict | None = None,
    request_body: dict | None = None,
    status_code: int | None = None,
    response_code: int | None = None,
    response_message: str | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    duration_ms: int | None = None,
    nickname: str | None = None,
    trace_id: str | None = None,
    identity_snapshot: dict[str, Any] | None = None,
) -> asyncio.Task[None] | None:
    payload = build_operation_log_payload(
        tenant_id=tenant_id,
        user_type=user_type,
        user_id=user_id,
        username=username,
        module=module,
        action=action,
        resource=resource,
        method=method,
        path=path,
        query_params=query_params,
        request_body=request_body,
        status_code=status_code,
        response_code=response_code,
        response_message=response_message,
        ip=ip,
        user_agent=user_agent,
        duration_ms=duration_ms,
        nickname=nickname,
        trace_id=trace_id,
        identity_snapshot=identity_snapshot,
    )
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_write_log_async(payload))
        return None
    task = loop.create_task(_write_log_async(payload))
    _active_writes.add(task)
    task.add_done_callback(_active_writes.discard)
    return task


__all__ = [
    "_fetch_user_info",
    "_write_log_async",
    "create_log_async",
]
