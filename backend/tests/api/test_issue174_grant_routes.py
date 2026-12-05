"""Exercise the tenant permission-role route with an isolated session."""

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
from app.repositories.tenant.tenant_permission_role_repository import (
    TenantPermissionRoleRepository,
)
from app.services.tenant import tenant_permission_role_service
from app.services.tenant.grant_authority_service import GrantAuthorityService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actor_permissions", "status_code"),
    [(set(), 403), ({174}, 200), ({174, 175}, 200)],
)
async def test_role_grant_route_respects_actor_permission_matrix(
    monkeypatch, actor_permissions: set[int], status_code: int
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
        is_active=True,
        sort_order=0,
        permissions=[],
        permissions_count=0,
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
        tenant_permission_role_service,
        "normalize_tenant_plan_permission_ids",
        AsyncMock(return_value=[174]),
    )
    monkeypatch.setattr(
        GrantAuthorityService,
        "_actor_permissions",
        AsyncMock(return_value=actor_permissions),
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
        response = await client.put(
            "/tenant/permission-roles/9/permissions", json={"permission_ids": [174]}
        )

    assert response.status_code == status_code
    if status_code == 200:
        assert response.json()["data"]["permission_ids"] == [174]
    else:
        assert role.permissions == []
    assert db.commit.await_count == 0
