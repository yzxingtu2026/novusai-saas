from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.base_model import utc_now
from app.enums.common import DeleteLevelEnum, RecycleStageEnum
from app.tasks import recycle_bin as recycle_bin_task


class _AsyncSessionContext:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_run_cleanup_promotes_module_stage_then_deletes_global_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()
    now = utc_now()
    monkeypatch.setattr(recycle_bin_task, "utc_now", lambda: now)
    queues = {
        ("tenant", "agents", RecycleStageEnum.MODULE.value): [
            [{"id": 1, "tenant_id": 7}],
            [],
        ],
        ("tenant", "agents", RecycleStageEnum.GLOBAL.value): [
            [{"id": 2, "tenant_id": 7}],
            [],
        ],
        ("admin", "tenants", RecycleStageEnum.MODULE.value): [
            [{"id": 3, "tenant_id": None}],
            [],
        ],
        ("admin", "tenants", RecycleStageEnum.GLOBAL.value): [
            [{"id": 4, "tenant_id": None}],
            [],
        ],
    }

    monkeypatch.setattr(
        recycle_bin_task,
        "_task_async_session",
        lambda: _AsyncSessionContext(db),
    )
    monkeypatch.setattr(
        recycle_bin_task,
        "get_cleanup_module_codes_for_side",
        lambda side: ["agents"] if side == "tenant" else ["tenants"],
    )

    async def fake_fetch_expired_rows(
        db,
        *,
        module_code: str,
        side: str,
        recycle_stage: str,
        cutoff,
        after,
    ):
        _ = (db, after)
        days = 30 if recycle_stage == RecycleStageEnum.MODULE.value else 45
        assert cutoff == now - timedelta(days=days)
        return [
            recycle_bin_task._ExpiredRow(
                id=row["id"], tenant_id=row["tenant_id"], timestamp=cutoff
            )
            for row in queues[(side, module_code, recycle_stage)].pop(0)
        ]

    monkeypatch.setattr(
        recycle_bin_task,
        "_fetch_expired_rows",
        fake_fetch_expired_rows,
    )
    monkeypatch.setattr(
        recycle_bin_task,
        "_process_expired_row",
        AsyncMock(return_value=(1, 0)),
    )

    result = await recycle_bin_task._run_cleanup(
        module_retention_days=30,
        global_retention_days=45,
    )

    assert result["total_promoted"] == 2
    assert result["total_deleted"] == 2
    assert result["promote_details"] == {
        "tenant:agents": 1,
        "admin:tenants": 1,
    }
    assert result["delete_details"] == {
        "tenant:agents": 1,
        "admin:tenants": 1,
    }


def test_cleanup_recycle_bin_uses_explicit_stage_retention_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_cleanup = AsyncMock(
        return_value={
            "total_promoted": 0,
            "total_deleted": 0,
            "promote_details": {},
            "delete_details": {},
            "module_retention_days": 15,
            "global_retention_days": 45,
        }
    )
    monkeypatch.setattr(recycle_bin_task, "_run_cleanup", run_cleanup)

    result = recycle_bin_task.cleanup_recycle_bin.run(
        module_retention_days=15,
        global_retention_days=45,
    )

    run_cleanup.assert_awaited_once_with(
        module_retention_days=15,
        global_retention_days=45,
    )
    assert result["module_retention_days"] == 15
    assert result["global_retention_days"] == 45


def test_cleanup_recycle_bin_rejects_retired_retention_days_parameter() -> None:
    with pytest.raises(TypeError):
        recycle_bin_task.cleanup_recycle_bin.run(retention_days=15)


@pytest.mark.asyncio
async def test_cleanup_advances_past_unprocessable_record_and_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()
    monkeypatch.setattr(
        recycle_bin_task, "_task_async_session", lambda: _AsyncSessionContext(db)
    )
    monkeypatch.setattr(
        recycle_bin_task,
        "get_cleanup_module_codes_for_side",
        lambda side: ["first", "second"] if side == "admin" else [],
    )
    visited: list[tuple[str, int]] = []

    async def fetch(_db, *, module_code, side, recycle_stage, cutoff, after):
        _ = side
        if recycle_stage == RecycleStageEnum.GLOBAL.value:
            return []
        ids = [1, 2] if module_code == "first" else [3]
        return [
            recycle_bin_task._ExpiredRow(id=item_id, tenant_id=None, timestamp=cutoff)
            for item_id in ids
            if after is None or item_id > after.id
        ][:1]

    async def process(_db, *, module_code, side, recycle_stage, cutoff, row):
        _ = (side, recycle_stage, cutoff)
        visited.append((module_code, row.id))
        return (0, 1) if row.id == 1 else (1, 0)

    monkeypatch.setattr(recycle_bin_task, "_fetch_expired_rows", fetch)
    monkeypatch.setattr(recycle_bin_task, "_process_expired_row", process)
    result = await recycle_bin_task._run_cleanup(
        module_retention_days=30, global_retention_days=30
    )

    assert visited == [("first", 1), ("first", 2), ("second", 3)]
    assert result["total_promoted"] == 2
    assert result["promotion_failures"] == {"admin:first": 1}


@pytest.mark.asyncio
async def test_cleanup_selects_expired_row_without_waiting_for_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()
    cutoff = utc_now() - timedelta(days=30)
    lock_item = AsyncMock(return_value=None)
    service = SimpleNamespace(
        repo=SimpleNamespace(lock_recycle_item=lock_item),
        promote_to_global=AsyncMock(),
    )
    monkeypatch.setattr(
        recycle_bin_task, "get_service", lambda *_args, **_kwargs: service
    )
    outcome = await recycle_bin_task._process_expired_row(
        db,
        module_code="tenant_org_nodes",
        side="tenant",
        recycle_stage=RecycleStageEnum.MODULE.value,
        cutoff=cutoff,
        row=recycle_bin_task._ExpiredRow(id=1, tenant_id=7, timestamp=cutoff),
    )
    assert outcome == (0, 0)
    lock_item.assert_awaited_once_with(
        1,
        delete_level=DeleteLevelEnum.TENANT.value,
        recycle_stage=RecycleStageEnum.MODULE.value,
        expired_before=cutoff,
        skip_locked=True,
    )
    service.promote_to_global.assert_not_awaited()
