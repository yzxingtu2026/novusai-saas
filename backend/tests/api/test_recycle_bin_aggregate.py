from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.api.admin import recycle_bin as admin_recycle_bin
from app.core.deps import get_current_active_admin, get_db
from app.enums.common import RecycleStageEnum
from app.enums.rbac import PermissionScope
from app.rbac.registry import permission_registry
from tests.route_test_helpers import make_authenticated_request


@pytest.mark.asyncio
async def test_admin_global_recycle_bin_list_queries_global_stage_without_level_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = SimpleNamespace(
        query_deleted_list=AsyncMock(
            return_value=([SimpleNamespace(id=1)], 1),
        )
    )
    serialize_deleted_items = AsyncMock(return_value=[{"id": 1}])

    monkeypatch.setattr(
        admin_recycle_bin,
        "get_module_config",
        lambda module, side: {"module": module, "side": side},
    )
    monkeypatch.setattr(
        admin_recycle_bin,
        "get_service",
        lambda _module, _side, _db: service,
    )
    monkeypatch.setattr(
        admin_recycle_bin,
        "serialize_deleted_items",
        serialize_deleted_items,
    )

    query = SimpleNamespace(page=1, size=20)
    response = await admin_recycle_bin.recycle_bin_list(
        make_authenticated_request("recycle_bin:read"),
        AsyncMock(),
        SimpleNamespace(id=1),
        query,
        module="agents",
    )

    service.query_deleted_list.assert_awaited_once_with(
        spec=query,
        delete_level=None,
        recycle_stage=RecycleStageEnum.GLOBAL.value,
    )
    serialize_deleted_items.assert_awaited_once()
    assert response["data"]["items"] == [{"id": 1}]


@pytest.mark.asyncio
async def test_admin_global_recycle_bin_restore_and_clear_cover_all_delete_levels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = SimpleNamespace(
        restore=AsyncMock(return_value=SimpleNamespace(id=9)),
        permanent_delete=AsyncMock(side_effect=[True, False]),
    )
    list_global_deleted_ids = AsyncMock(return_value=[3, 4])

    monkeypatch.setattr(
        admin_recycle_bin,
        "get_module_config",
        lambda module, side: {"module": module, "side": side},
    )
    monkeypatch.setattr(
        admin_recycle_bin,
        "get_service",
        lambda _module, _side, _db: service,
    )
    monkeypatch.setattr(
        admin_recycle_bin,
        "list_global_deleted_ids",
        list_global_deleted_ids,
    )

    db = AsyncMock()
    db.commit = AsyncMock()
    admin = SimpleNamespace(id=1)

    await admin_recycle_bin.recycle_bin_restore(
        make_authenticated_request("recycle_bin:delete", method="POST"),
        db,
        admin,
        module="agents",
        item_id=9,
    )

    service.restore.assert_awaited_once_with(
        9,
        recycle_stage=RecycleStageEnum.GLOBAL.value,
        delete_level=None,
    )

    response = await admin_recycle_bin.recycle_bin_clear_module(
        make_authenticated_request("recycle_bin:delete", method="DELETE"),
        db,
        admin,
        module="agents",
    )

    list_global_deleted_ids.assert_awaited_once_with(
        db,
        "agents",
        "admin",
        aggregate_all_levels=True,
    )
    assert service.permanent_delete.await_count == 2
    for call in service.permanent_delete.await_args_list:
        assert call.kwargs == {"delete_level": None}
    assert response["data"]["count"] == 1


def test_admin_recycle_bin_operations_are_registered_under_the_menu() -> None:
    for action in ("read", "delete"):
        permission = permission_registry.get(
            f"recycle_bin:{action}", PermissionScope.ADMIN
        )
        assert permission is not None
        assert (permission.action, permission.parent_code) == (
            action,
            "menu:admin.recycle_bin",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("permissions", "read_status", "write_status"),
    [
        ({"recycle_bin:read"}, 200, 403),
        ({"recycle_bin:delete"}, 403, 200),
        ({"menu:admin.recycle_bin"}, 403, 403),
    ],
    ids=["read-only", "may-delete", "menu-only"],
)
async def test_admin_recycle_bin_requires_distinct_read_and_delete_permissions(
    monkeypatch: pytest.MonkeyPatch,
    permissions: set[str],
    read_status: int,
    write_status: int,
) -> None:
    db = SimpleNamespace(commit=AsyncMock())
    service = SimpleNamespace(permanent_delete=AsyncMock(return_value=True))
    monkeypatch.setattr(
        admin_recycle_bin,
        "get_service",
        lambda _module, _side, _db: service,
    )

    async def current_admin(request: Request) -> SimpleNamespace:
        request.state.user_permissions = permissions
        return SimpleNamespace(id=1)

    app = FastAPI()
    app.dependency_overrides[get_current_active_admin] = current_admin
    app.dependency_overrides[get_db] = lambda: db
    app.include_router(admin_recycle_bin.router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        read = await client.get("/recycle-bin/modules")
        write = await client.delete("/recycle-bin/tenants/7")

    assert read.status_code == read_status
    if read_status == 200:
        assert "tenants" in read.json()["data"]
    assert write.status_code == write_status
    if write_status == 200:
        service.permanent_delete.assert_awaited_once_with(7, delete_level=None)
        db.commit.assert_awaited_once()
    else:
        service.permanent_delete.assert_not_awaited()
        db.commit.assert_not_awaited()
