"""Behavioral: platform organization routes apply the root destination policy."""

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.api.admin.organization import router
from app.core.deps import get_current_active_admin, get_db
from app.models import Admin, AdminOrgNode
from app.services.system.admin_org_node_service import AdminOrgNodeService
from tests.integration.test_org_permission_boundary_postgresql import (
    organizations as organizations,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("suffix", "body", "permission"),
    [
        ("", {"parent_id": None}, "organization:update"),
        ("/move", {"new_parent_id": None}, "organization:move"),
    ],
)
async def test_root_destination_requires_root_management(
    organizations, suffix, body, permission
):
    async with organizations.begin() as db:
        service = AdminOrgNodeService(db)
        parent = await service.create_org_node("Parent")
        child = await service.create_org_node("Child", parent_id=parent.id)
        parent_id, child_id = parent.id, child.id
        db.add_all(
            [
                Admin(
                    id=51,
                    username="department-admin",
                    email="department-admin@example.invalid",
                    password_hash="fixture",
                    org_node_id=parent_id,
                ),
                Admin(
                    id=52,
                    username="platform-admin",
                    email="platform-admin@example.invalid",
                    password_hash="fixture",
                    is_super=True,
                ),
            ]
        )

    app = FastAPI()
    actor_id = 51

    @app.middleware("http")
    async def permission_state(request: Request, call_next):
        request.state.user_permissions = {permission}
        return await call_next(request)

    async def session():
        async with organizations() as db:
            yield db

    async def current_admin():
        async with organizations() as db:
            return await db.get(Admin, actor_id)

    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_active_admin] = current_admin
    app.include_router(router, prefix="/admin")

    path = f"/admin/organization/{child_id}{suffix}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://fixture.invalid"
    ) as client:
        denied = await client.put(path, json=body)
        assert denied.status_code == 403
        async with organizations() as db:
            node = await db.get(AdminOrgNode, child_id)
            assert (node.parent_id, node.path) == (
                parent_id,
                f"/{parent_id}/{child_id}/",
            )

        actor_id = 52
        accepted = await client.put(path, json=body)
        assert accepted.status_code == 200
        assert accepted.json()["data"]["parent_id"] is None

    async with organizations() as db:
        node = await db.get(AdminOrgNode, child_id)
        assert (node.parent_id, node.path) == (None, f"/{child_id}/")
