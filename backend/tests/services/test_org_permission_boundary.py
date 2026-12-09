"""Organization grants are bounded by their direct parent in both portals."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.exceptions import BusinessException
from app.models.org.admin_org_node import AdminOrgNode, admin_org_node_permissions
from app.models.org.tenant_org_node import TenantOrgNode, tenant_org_node_permissions
from app.services.common.org_permission_boundary import OrgPermissionBoundary
from app.services.system.admin_org_node_service import AdminOrgNodeService
from app.services.tenant.tenant_org_node_service import TenantOrgNodeService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "table", "tenant_id"),
    [
        (AdminOrgNode, admin_org_node_permissions, 0),
        (TenantOrgNode, tenant_org_node_permissions, 7),
    ],
)
async def test_direct_parent_rejects_outside_grants_and_allows_explicit_empty(
    mock_db, model, table, tenant_id
):
    boundary = OrgPermissionBoundary(mock_db, model, table, tenant_id)
    boundary.direct_ids = AsyncMock(return_value={10, 20})

    await boundary.validate(1, [])
    await boundary.validate(1, [10])
    await boundary.validate(None, [99])  # Root nodes keep their catalog.
    with pytest.raises(BusinessException) as error:
        await boundary.validate(1, [10, 99])

    assert error.value.data == {"forbidden_permission_ids": [99]}


@pytest.mark.asyncio
async def test_convergence_uses_current_enabled_parent_grants(mock_db):
    boundary = OrgPermissionBoundary(
        mock_db, TenantOrgNode, tenant_org_node_permissions, 7
    )
    boundary.direct_ids = AsyncMock(side_effect=[{10}, set(), set()])
    await boundary.converge(2, 1)
    await boundary.converge_descendants(
        [SimpleNamespace(id=3, parent_id=2), SimpleNamespace(id=4, parent_id=3)]
    )

    statements = [str(call.args[0]) for call in mock_db.execute.call_args_list]
    assert "NOT IN" in statements[0]
    assert "NOT IN" not in statements[1]
    assert "NOT IN" not in statements[2]
    assert boundary.direct_ids.await_args_list[1].args == (2,)
    assert boundary.direct_ids.await_args_list[2].args == (3,)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_type", "module"),
    [
        (AdminOrgNodeService, "app.services.system.admin_org_node_service"),
        (TenantOrgNodeService, "app.services.tenant.tenant_org_node_service"),
    ],
)
async def test_create_checks_parent_before_write_and_preserves_empty_list(
    mock_db, service_type, module
):
    events = []
    boundary = MagicMock()
    boundary.lock = AsyncMock(side_effect=lambda: events.append("lock"))
    boundary.validate = AsyncMock(side_effect=lambda *_: events.append("validate"))
    node = SimpleNamespace(id=2, parent_id=1, permissions=[], type="department")
    service = object.__new__(service_type)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.create = AsyncMock(
        side_effect=lambda *_: events.append("create") or node
    )
    service.repo.update = AsyncMock(return_value=node)
    service.repo.get_by_id = AsyncMock(return_value=node)
    service.repo.get_with_members = AsyncMock(return_value=node)
    service.validate_parent = AsyncMock(return_value=("/1/", 1))
    service._assign_permissions = AsyncMock()
    if service_type is TenantOrgNodeService:
        service.tenant_id = 7
        service._sync_scope_policy = AsyncMock()
    else:
        service._upsert_scope_policy = AsyncMock()
    with patch(f"{module}.OrgPermissionBoundary", return_value=boundary):
        await service.create_org_node("child", parent_id=1, permission_ids=[])

    assert events[:3] == ["lock", "validate", "create"]
    boundary.validate.assert_awaited_once_with(1, [])
    service._assign_permissions.assert_awaited_once_with(node, [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_type", "module"),
    [
        (AdminOrgNodeService, "app.services.system.admin_org_node_service"),
        (TenantOrgNodeService, "app.services.tenant.tenant_org_node_service"),
    ],
)
async def test_update_and_move_converge_existing_grants_and_descendants(
    mock_db, service_type, module
):
    boundary = MagicMock()
    boundary.lock = AsyncMock()
    boundary.validate = AsyncMock()
    boundary.converge = AsyncMock()
    boundary.converge_descendants = AsyncMock()
    node = SimpleNamespace(
        id=2,
        parent_id=1,
        permissions=[SimpleNamespace(id=10)],
        is_system=False,
        is_active=True,
        scope_mode="self",
        custom_org_node_ids=[],
    )
    descendants = [SimpleNamespace(id=3, parent_id=2)]
    service = object.__new__(service_type)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.get_by_id = AsyncMock(return_value=node)
    service.repo.update = AsyncMock(return_value=node)
    service.repo.get_with_members = AsyncMock(return_value=node)
    service.repo.get_descendants = AsyncMock(return_value=descendants)
    service._assign_permissions = AsyncMock()
    service.move_node = AsyncMock()
    if service_type is TenantOrgNodeService:
        service.tenant_id = 7
        service._sync_scope_policy = AsyncMock()
    else:
        service._upsert_scope_policy = AsyncMock()

    with patch(f"{module}.OrgPermissionBoundary", return_value=boundary):
        await service.update_org_node(2, {"permission_ids": []})
        await service.move_org_node(2, 4)

    boundary.validate.assert_awaited_once_with(1, [])
    service._assign_permissions.assert_awaited_once_with(node, [])
    assert boundary.converge.await_args_list[0].args == (2, 1)
    assert boundary.converge.await_args_list[1].args == (2, 4)
    assert boundary.converge_descendants.await_count == 2


@pytest.mark.asyncio
async def test_transaction_lock_is_requested_for_each_tree(mock_db):
    for model, table, tenant_id in (
        (AdminOrgNode, admin_org_node_permissions, 0),
        (TenantOrgNode, tenant_org_node_permissions, 7),
    ):
        await OrgPermissionBoundary(mock_db, model, table, tenant_id).lock()
    statements = [str(call.args[0]) for call in mock_db.execute.call_args_list]
    assert all("pg_advisory_xact_lock" in statement for statement in statements)
    keys = [
        list(call.args[0].compile().params.values())[0]
        for call in mock_db.execute.call_args_list
    ]
    assert keys == [202000000, 202000007]


@pytest.mark.asyncio
async def test_concurrent_submission_rechecks_parent_after_lock_release():
    # Emulate transaction-scoped advisory-lock ownership without a local DB.
    gate = asyncio.Lock()
    parent_grants = {10}

    class Session:
        async def execute(self, statement):
            if "pg_advisory_xact_lock" in str(statement):
                await gate.acquire()
                return None
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: list(parent_grants))
            )

    session = Session()
    first = OrgPermissionBoundary(session, AdminOrgNode, admin_org_node_permissions)
    second = OrgPermissionBoundary(session, AdminOrgNode, admin_org_node_permissions)
    await first.lock()
    competing = asyncio.create_task(second.lock())
    await asyncio.sleep(0)
    assert not competing.done()

    parent_grants.clear()  # First transaction removes the grant and commits.
    gate.release()
    await competing
    with pytest.raises(BusinessException):
        await second.validate(1, [10])
    gate.release()


@pytest.mark.asyncio
async def test_reparent_rewrites_descendant_paths_and_levels_from_old_tree(mock_db):
    service = object.__new__(AdminOrgNodeService)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.update = AsyncMock()
    descendants = [
        SimpleNamespace(id=3, path="/1/2/3/", level=3),
        SimpleNamespace(id=4, path="/1/2/3/4/", level=4),
    ]

    await service._update_descendants_path(
        2, "/1/2/", "/9/2/", 3, descendants=descendants, old_level=2
    )

    assert service.repo.update.await_args_list[0].args == (
        3,
        {"path": "/9/2/3/", "level": 4},
    )
    assert service.repo.update.await_args_list[1].args == (
        4,
        {"path": "/9/2/3/4/", "level": 5},
    )
