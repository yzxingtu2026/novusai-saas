from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.api.admin import organization as admin_organization
from app.api.tenant import organization as tenant_organization
from app.core.deps import (
    get_current_active_admin,
    get_current_active_tenant_admin,
    get_db,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["admin", "tenant"])
async def test_organization_recycle_bin_routes_precede_detail_and_keep_permissions(
    side: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = admin_organization if side == "admin" else tenant_organization
    controller = (
        admin_organization.AdminOrganizationController
        if side == "admin"
        else tenant_organization.TenantOrganizationController
    )
    service_class = (
        admin_organization.AdminOrgNodeService
        if side == "admin"
        else tenant_organization.TenantOrgNodeService
    )
    actor = (
        SimpleNamespace(id=1, is_super=True)
        if side == "admin"
        else SimpleNamespace(id=1, tenant_id=7, is_owner=True)
    )
    prefix = f"/{side}/organization"
    db = SimpleNamespace()

    monkeypatch.setattr(
        service_class,
        "query_deleted_list",
        AsyncMock(return_value=([SimpleNamespace(id=42)], 1)),
    )
    monkeypatch.setattr(service_class, "count_deleted", AsyncMock(return_value=1))
    monkeypatch.setattr(
        service_class,
        "get_org_node_detail",
        AsyncMock(return_value=SimpleNamespace(id=17)),
    )
    monkeypatch.setattr(
        module,
        "_serialize_org_node_detail",
        lambda node, **_: {"id": node.id},
    )

    authority_class = (
        admin_organization.AdminOrgAuthorityService
        if side == "admin"
        else tenant_organization.TenantOrgAuthorityService
    )
    monkeypatch.setattr(
        module,
        authority_class.__name__,
        lambda *_args: SimpleNamespace(
            can_view_org_node=AsyncMock(return_value=True),
            can_manage_member_ai_for_node=AsyncMock(return_value=False),
            can_assign_permissions_for_node=AsyncMock(return_value=False),
        ),
    )

    app = FastAPI()
    app.include_router(controller.get_router(), prefix=f"/{side}")

    async def current_actor(request: Request) -> SimpleNamespace:
        return actor

    app.dependency_overrides[
        get_current_active_admin if side == "admin" else get_current_active_tenant_admin
    ] = current_actor
    app.dependency_overrides[get_db] = lambda: db

    @app.middleware("http")
    async def set_permissions(request: Request, call_next):
        request.state.user_permissions = set(
            request.headers.get("x-permissions", "").split(",")
        )
        return await call_next(request)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        list_response = await client.get(
            f"{prefix}/recycle-bin",
            headers={"x-permissions": "organization:recycle_bin"},
        )
        count_response = await client.get(
            f"{prefix}/recycle-bin/count",
            headers={"x-permissions": "organization:recycle_bin"},
        )
        detail_response = await client.get(
            f"{prefix}/17", headers={"x-permissions": "organization:detail"}
        )
        forbidden_response = await client.get(f"{prefix}/recycle-bin")

    assert list_response.status_code == 200
    assert list_response.json()["data"]["items"][0]["id"] == 42
    assert count_response.status_code == 200
    assert count_response.json()["data"]["count"] == 1
    assert detail_response.status_code == 200
    assert detail_response.json()["data"]["id"] == 17
    assert forbidden_response.status_code == 403
