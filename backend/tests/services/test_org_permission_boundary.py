"""Organization grants are bounded when new permissions are assigned."""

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
async def test_existing_grants_are_grandfathered_but_new_grants_are_checked(mock_db):
    boundary = OrgPermissionBoundary(
        mock_db, TenantOrgNode.__table__, tenant_org_node_permissions, tenant_id=7
    )
    boundary.direct_ids = AsyncMock(return_value={10, 20})

    await boundary.require_new_grants(1, {10, 20})

    with pytest.raises(BusinessException) as error:
        await boundary.require_new_grants(1, {20, 30})

    assert error.value.data == {"forbidden_permission_ids": [30]}


@pytest.mark.asyncio
async def test_explicit_removal_and_root_catalog_remain_allowed(mock_db):
    boundary = OrgPermissionBoundary(
        mock_db, AdminOrgNode.__table__, admin_org_node_permissions
    )
    boundary.direct_ids = AsyncMock(return_value={10})

    await boundary.require_new_grants(1, [])
    await boundary.require_new_grants(None, [99])


@pytest.mark.asyncio
async def test_parent_grant_query_is_scoped_to_the_tenant(mock_db):
    boundary = OrgPermissionBoundary(
        mock_db, TenantOrgNode.__table__, tenant_org_node_permissions, tenant_id=7
    )
    mock_db.execute.return_value = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: [10])
    )

    assert await boundary.direct_ids(3) == {10}

    statement = mock_db.execute.await_args.args[0]
    sql = str(statement)
    assert "tenant_org_nodes.tenant_id" in sql
    assert "tenant_org_nodes.id" in sql


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_type", "module"),
    [
        (AdminOrgNodeService, "app.services.system.admin_org_node_service"),
        (TenantOrgNodeService, "app.services.tenant.tenant_org_node_service"),
    ],
)
async def test_create_checks_new_grants_before_writing(mock_db, service_type, module):
    events = []
    boundary = MagicMock()
    boundary.lock = AsyncMock(side_effect=lambda: events.append("lock"))
    boundary.require_new_grants = AsyncMock(
        side_effect=lambda *_: events.append("validate")
    )
    node = SimpleNamespace(id=2, parent_id=1, permissions=[], type="department")
    service = object.__new__(service_type)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.create = AsyncMock(
        side_effect=lambda *_args: events.append("create") or node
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
        await service.create_org_node("child", parent_id=1, permission_ids=[10])

    assert events[:3] == ["lock", "validate", "create"]
    boundary.require_new_grants.assert_awaited_once_with(1, [10])
    service._assign_permissions.assert_awaited_once_with(node, [10])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_type", "module"),
    [
        (AdminOrgNodeService, "app.services.system.admin_org_node_service"),
        (TenantOrgNodeService, "app.services.tenant.tenant_org_node_service"),
    ],
)
async def test_edit_preserves_old_ids_and_checks_only_additions(
    mock_db, service_type, module
):
    boundary = MagicMock()
    boundary.lock = AsyncMock()
    boundary.direct_ids = AsyncMock(return_value={10})
    boundary.require_new_grants = AsyncMock()
    node = SimpleNamespace(
        id=2,
        parent_id=1,
        permissions=[SimpleNamespace(id=10)],
        is_system=False,
        is_active=True,
        scope_mode="self",
        custom_org_node_ids=[],
    )
    service = object.__new__(service_type)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.get_by_id = AsyncMock(return_value=node)
    service.repo.update = AsyncMock(return_value=node)
    service.repo.get_with_members = AsyncMock(return_value=node)
    service._assign_permissions = AsyncMock()
    if service_type is TenantOrgNodeService:
        service.tenant_id = 7
        service._sync_scope_policy = AsyncMock()
    else:
        service._upsert_scope_policy = AsyncMock()

    with patch(f"{module}.OrgPermissionBoundary", return_value=boundary):
        await service.update_org_node(2, {"permission_ids": [10, 20]})

    if service_type is AdminOrgNodeService:
        boundary.direct_ids.assert_awaited_once_with(2, enabled_only=False)
    boundary.require_new_grants.assert_awaited_once_with(1, {20})
    service._assign_permissions.assert_awaited_once_with(node, [10, 20], {10})


@pytest.mark.asyncio
async def test_parent_move_is_serialized_without_rewriting_existing_grants(mock_db):
    boundary = MagicMock()
    boundary.lock = AsyncMock()
    node = SimpleNamespace(id=2, parent_id=1)
    service = object.__new__(AdminOrgNodeService)
    service.db = mock_db
    service.repo = MagicMock()
    service.repo.get_with_members = AsyncMock(return_value=node)
    service.move_node = AsyncMock()

    with patch(
        "app.services.system.admin_org_node_service.OrgPermissionBoundary",
        return_value=boundary,
    ):
        result = await service.move_org_node(2, 4)

    boundary.lock.assert_awaited_once_with()
    service.move_node.assert_awaited_once_with(2, 4)
    assert result is node


@pytest.mark.asyncio
async def test_two_key_lock_namespaces_platform_and_tenant_trees(mock_db):
    for model, table, tenant_id in (
        (AdminOrgNode, admin_org_node_permissions, None),
        (TenantOrgNode, tenant_org_node_permissions, 7),
    ):
        await OrgPermissionBoundary(
            mock_db, model.__table__, table, tenant_id=tenant_id
        ).lock()

    statements = [call.args[0] for call in mock_db.execute.await_args_list]
    assert all("pg_advisory_xact_lock" in str(statement) for statement in statements)
    assert [list(statement.compile().params.values()) for statement in statements] == [
        [0x4F524747, 0],
        [0x4F524747, 7],
    ]
