from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.system import tenant_org_recycle_service as recycle_service


@pytest.mark.asyncio
async def test_admin_tenant_org_restore_uses_record_owner_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: 42)
    owner = SimpleNamespace(restore=AsyncMock(return_value=SimpleNamespace(id=9)))
    constructed: list[int] = []

    def owner_service(_db, tenant_id):
        assert _db is db
        constructed.append(tenant_id)
        return owner

    monkeypatch.setattr(recycle_service, "TenantOrgNodeService", owner_service)
    service = recycle_service.AdminTenantOrgRecycleService(db)

    result = await service.restore(9, delete_level=None)

    assert result.id == 9
    assert constructed == [42]
    owner.restore.assert_awaited_once_with(9, recycle_stage="global", delete_level=None)


@pytest.mark.asyncio
async def test_admin_tenant_org_rejects_module_stage_restore() -> None:
    db = AsyncMock()
    service = recycle_service.AdminTenantOrgRecycleService(db)

    assert await service.restore(9, recycle_stage="module") is None
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_tenant_org_rejects_missing_global_record() -> None:
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: None)
    service = recycle_service.AdminTenantOrgRecycleService(db)

    assert await service.permanent_delete(9, delete_level=None) is False
