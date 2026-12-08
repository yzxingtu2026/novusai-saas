"""
Recycle-bin scheduled task / 回收站定时任务
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select

from app.api.shared.recycle_bin_registry import (
    RecycleBinSide,
    get_cleanup_module_codes_for_side,
    get_delete_scope,
    get_model,
    get_service,
    get_tenant_field_name,
)
from app.core.base_model import utc_now
from app.core.config import settings
from app.core.i18n import _
from app.core.logging import LogManager
from app.enums.common import RecycleStageEnum
from app.tasks.async_db import task_async_session as _task_async_session
from app.tasks.base import BaseTask, register_task

logger = LogManager.get_logger("task")

_SIDE_ORDER: tuple[RecycleBinSide, ...] = ("tenant", "admin")
_BATCH_SIZE = 100


@dataclass(frozen=True)
class _ExpiredRow:
    id: int
    tenant_id: int | None
    timestamp: datetime


def _resolve_retention_days(
    *,
    module_retention_days: int | None,
    global_retention_days: int | None,
) -> tuple[int, int]:
    return (
        module_retention_days or settings.RECYCLE_BIN_MODULE_RETENTION_DAYS,
        global_retention_days or settings.RECYCLE_BIN_GLOBAL_RETENTION_DAYS,
    )


async def _fetch_expired_rows(
    db: Any,
    *,
    module_code: str,
    side: RecycleBinSide,
    recycle_stage: str,
    cutoff: datetime,
    after: _ExpiredRow | None,
    limit: int | None = None,
) -> list[_ExpiredRow]:
    model_cls = get_model(module_code)
    tenant_field = get_tenant_field_name(model_cls) if side == "tenant" else None
    time_field = (
        model_cls.deleted_at
        if recycle_stage == RecycleStageEnum.MODULE.value
        else model_cls.promoted_to_global_at
    )
    columns = [model_cls.id, time_field]
    if tenant_field:
        columns.append(getattr(model_cls, tenant_field))

    stmt = select(*columns).where(
        model_cls.is_deleted.is_(True),
        model_cls.delete_level == get_delete_scope(side),
        model_cls.recycle_stage == recycle_stage,
        time_field < cutoff,
    )
    if after is not None:
        stmt = stmt.where(
            or_(
                time_field > after.timestamp,
                and_(time_field == after.timestamp, model_cls.id > after.id),
            )
        )
    stmt = stmt.order_by(time_field.asc(), model_cls.id.asc()).limit(
        _BATCH_SIZE if limit is None else limit
    )
    rows = (await db.execute(stmt)).all()
    return [
        _ExpiredRow(
            id=row[0], timestamp=row[1], tenant_id=row[2] if tenant_field else None
        )
        for row in rows
    ]


async def _process_expired_row(
    db: Any,
    *,
    module_code: str,
    side: RecycleBinSide,
    recycle_stage: str,
    cutoff: datetime,
    row: _ExpiredRow,
) -> tuple[int, int]:
    """Recheck the candidate under its write lock before the domain command."""
    if side == "tenant" and row.tenant_id is None:
        await db.rollback()
        logger.warning(
            "Recycle bin item has no owner module={} side={} stage={} item_id={}",
            module_code,
            side,
            recycle_stage,
            row.id,
        )
        return 0, 1

    try:
        service = get_service(module_code, side, db, tenant_id=row.tenant_id)
        item = await service.repo.lock_recycle_item(
            row.id,
            delete_level=get_delete_scope(side),
            recycle_stage=recycle_stage,
            expired_before=cutoff,
            skip_locked=True,
        )
        result = None
        if item is not None:
            if recycle_stage == RecycleStageEnum.MODULE.value:
                result = await service.promote_to_global(row.id)
            else:
                result = await service.permanent_delete(row.id)
        if result:
            await db.commit()
            return 1, 0
        await db.rollback()
        if item is None:
            return 0, 0
        failure = "command_refused"
    except Exception as exc:
        await db.rollback()
        failure = type(exc).__name__

    logger.warning(
        "Recycle bin item failed module={} side={} stage={} item_id={} reason={}",
        module_code,
        side,
        recycle_stage,
        row.id,
        failure,
    )
    return 0, 1


async def _process_recycle_stage(
    db: Any, *, recycle_stage: str, cutoff: datetime
) -> tuple[dict[str, int], dict[str, int]]:
    processed: dict[str, int] = {}
    failures: dict[str, int] = {}
    for side in _SIDE_ORDER:
        for module_code in get_cleanup_module_codes_for_side(side):
            module_key = f"{side}:{module_code}"
            after = None
            while True:
                try:
                    rows = await _fetch_expired_rows(
                        db,
                        module_code=module_code,
                        side=side,
                        recycle_stage=recycle_stage,
                        cutoff=cutoff,
                        after=after,
                    )
                except Exception as exc:
                    await db.rollback()
                    failures[module_key] = failures.get(module_key, 0) + 1
                    logger.error(
                        "Recycle bin page failed module={} side={} stage={} reason={}",
                        module_code,
                        side,
                        recycle_stage,
                        type(exc).__name__,
                    )
                    break
                if not rows:
                    await db.rollback()
                    break

                # Advance even on a blocked item. It remains eligible in the next run.
                after = rows[-1]
                for row in rows:
                    ok, failed = await _process_expired_row(
                        db,
                        module_code=module_code,
                        side=side,
                        recycle_stage=recycle_stage,
                        cutoff=cutoff,
                        row=row,
                    )
                    if ok:
                        processed[module_key] = processed.get(module_key, 0) + ok
                    if failed:
                        failures[module_key] = failures.get(module_key, 0) + failed
    return processed, failures


async def _run_cleanup(
    *,
    module_retention_days: int,
    global_retention_days: int,
) -> dict[str, Any]:
    now = utc_now()
    async with _task_async_session() as db:
        promoted, promotion_failures = await _process_recycle_stage(
            db,
            recycle_stage=RecycleStageEnum.MODULE.value,
            cutoff=now - timedelta(days=module_retention_days),
        )
        deleted, deletion_failures = await _process_recycle_stage(
            db,
            recycle_stage=RecycleStageEnum.GLOBAL.value,
            cutoff=now - timedelta(days=global_retention_days),
        )

    return {
        "total_promoted": sum(promoted.values()),
        "total_deleted": sum(deleted.values()),
        "total_failed": sum(promotion_failures.values())
        + sum(deletion_failures.values()),
        "promote_details": promoted,
        "delete_details": deleted,
        "promotion_failures": promotion_failures,
        "deletion_failures": deletion_failures,
        "module_retention_days": module_retention_days,
        "global_retention_days": global_retention_days,
    }


@register_task(
    queue="scheduled",
    description=(
        "Advance expired module-stage recycle-bin records to global stage, "
        "then permanently delete expired global-stage records / "
        "推进模块回收站过期记录到总回收站，并清理总回收站过期记录"
    ),
    max_retries=1,
)
def cleanup_recycle_bin(
    self: BaseTask,
    module_retention_days: int | None = None,
    global_retention_days: int | None = None,
) -> dict[str, Any]:
    """
    Execute two-stage recycle-bin cleanup / 执行两阶段回收站清理

    Args:
        module_retention_days: 模块回收站保留天数 / Module recycle-bin retention days
        global_retention_days: 总回收站保留天数 / Global recycle-bin retention days
    """

    start = time.monotonic()
    resolved_module_days, resolved_global_days = _resolve_retention_days(
        module_retention_days=module_retention_days,
        global_retention_days=global_retention_days,
    )

    logger.info(
        "Recycle-bin cleanup start module_retention_days={} global_retention_days={}",
        resolved_module_days,
        resolved_global_days,
    )

    loop = asyncio.new_event_loop()
    try:
        result = loop.run_until_complete(
            _run_cleanup(
                module_retention_days=resolved_module_days,
                global_retention_days=resolved_global_days,
            )
        )
    finally:
        loop.close()

    elapsed = time.monotonic() - start
    logger.info(
        "{} promoted={} deleted={} module_retention_days={} global_retention_days={} elapsed={}s",
        _("task.log.recycle_bin_cleanup_total"),
        result["total_promoted"],
        result["total_deleted"],
        resolved_module_days,
        resolved_global_days,
        round(elapsed, 2),
    )

    return {
        **result,
        "elapsed_seconds": round(elapsed, 2),
    }


__all__ = ["cleanup_recycle_bin"]
