"""Exercise tenant role grants at the real route and service boundary."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.tenant import permission_roles
from app.core.deps import get_current_active_tenant_admin, get_db
from app.exceptions import BusinessException
from app.rbac.services.permission_service import PermissionService
from app.repositories.tenant.tenant_permission_role_repository import (
    TenantPermissionRoleRepository,
)
from app.services.tenant import tenant_permission_role_service
from app.services.tenant.grant_authority_service import (
    ROLE_GRANT_PERMISSION,
    GrantAuthorityService,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "payload", "existing", "grant", "allowed", "expected", "retained"),
    [
        ("/permissions", {"permission_ids": [174]}, [], False, {174}, 403, []),
        ("/permissions", {"permission_ids": [174]}, [], True, set(), 403, []),
        ("/permissions", {"permission_ids": [174]}, [], True, {174}, 200, [174]),
        ("/permissions", {"permission_ids": []}, [174], True, set(), 403, [174]),
        ("", {"is_active": True}, [174], False, {174}, 403, [174]),
        ("", {"is_active": True}, [174], True, {174}, 200, [174]),
        (
            "",
            {"name": "Renamed", "permission_ids": [174]},
            [174],
            False,
            set(),
            200,
            [174],
        ),
    ],
)
async def test_role_grant_route_checks_current_authority(
    monkeypatch, path, payload, existing, grant, allowed, expected, retained
) -> None:
    db = AsyncMock()
    permission = SimpleNamespace(id=174, code="attachment:preview_url")
    role = SimpleNamespace(
        id=9,
        tenant_id=3,
        name="operator",
        code="operator",
        description=None,
        is_system=False,
        is_active=False,
        sort_order=0,
        permissions=[permission for _ in existing],
        permissions_count=len(existing),
        member_count=0,
        created_at=None,
        updated_at=None,
    )
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalars.return_value.all.return_value = [permission]
    monkeypatch.setattr(
        TenantPermissionRoleRepository, "get_by_id", AsyncMock(return_value=role)
    )
    monkeypatch.setattr(
        TenantPermissionRoleRepository, "name_exists", AsyncMock(return_value=False)
    )

    async def update(_repo, _role_id, data):
        for key, value in data.items():
            setattr(role, key, value)
        return role

    monkeypatch.setattr(TenantPermissionRoleRepository, "update", update)
    monkeypatch.setattr(
        tenant_permission_role_service,
        "normalize_tenant_plan_permission_ids",
        AsyncMock(return_value=[174]),
    )
    monkeypatch.setattr(
        GrantAuthorityService, "_actor", AsyncMock(return_value=SimpleNamespace(id=7))
    )
    monkeypatch.setattr(
        PermissionService,
        "get_tenant_admin_permissions",
        AsyncMock(return_value={ROLE_GRANT_PERMISSION} if grant else set()),
    )
    monkeypatch.setattr(
        PermissionService,
        "get_tenant_admin_effective_permission_ids",
        AsyncMock(return_value=allowed),
    )

    app = FastAPI()
    app.include_router(permission_roles.router, prefix="/tenant")

    @app.middleware("http")
    async def permission_state(request: Request, call_next):
        request.state.user_permissions = {"*"}
        return await call_next(request)

    async def db_override():
        yield db

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_active_tenant_admin] = lambda: SimpleNamespace(
        id=7, tenant_id=3
    )

    @app.exception_handler(BusinessException)
    async def business_error(_request, _error):
        return JSONResponse({"error": "grant denied"}, status_code=403)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.put(f"/tenant/permission-roles/9{path}", json=payload)

    assert response.status_code == expected
    assert [entry.id for entry in role.permissions] == retained
    if expected == 200:
        assert response.json()["data"]["permission_ids"] == retained
        if "name" in payload:
            assert role.name == "Renamed"
    if "is_active" in payload:
        assert role.is_active is (expected == 200)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("has_grant", "allowed", "accepted"),
    [
        (False, {1, 2}, False),
        (True, {1, 2}, True),
        (True, {1}, False),
        (True, {2}, False),
    ],
)
async def test_position_checks_both_grant_sources(
    monkeypatch, has_grant, allowed, accepted
):
    db = AsyncMock()
    node_permission = SimpleNamespace(id=1, is_enabled=True, is_deleted=False)
    role_permission = SimpleNamespace(id=2, is_enabled=True, is_deleted=False)
    node = SimpleNamespace(permissions=[node_permission])
    role = SimpleNamespace(id=9, is_active=True, permissions=[role_permission])
    node_result = MagicMock()
    node_result.scalar_one_or_none.return_value = node
    role_result = MagicMock()
    role_result.scalars.return_value = [role]
    db.execute.side_effect = [node_result, role_result]
    monkeypatch.setattr(
        GrantAuthorityService, "_actor", AsyncMock(return_value=SimpleNamespace(id=7))
    )
    monkeypatch.setattr(
        PermissionService,
        "get_tenant_admin_permissions",
        AsyncMock(return_value={ROLE_GRANT_PERMISSION} if has_grant else set()),
    )
    monkeypatch.setattr(
        PermissionService,
        "get_tenant_admin_effective_permission_ids",
        AsyncMock(return_value=allowed),
    )

    grant = GrantAuthorityService(db, tenant_id=3)
    if accepted:
        await grant.require_position(7, org_node_id=4, role_id=9)
    else:
        with pytest.raises(BusinessException):
            await grant.require_position(7, org_node_id=4, role_id=9)
