"""Verify the organization write boundary against isolated PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api.admin.organization import _serialize_org_node_detail as admin_detail
from app.api.tenant.organization import _serialize_org_node_detail as tenant_detail
from app.core.base_model import Base
from app.exceptions import BusinessException
from app.models import Permission, Tenant, TenantAdmin, TenantPlan
from app.models.tenant.tenant_plan import tenant_plan_permissions
from app.services.system.admin_org_node_service import AdminOrgNodeService
from app.services.tenant.tenant_org_node_service import TenantOrgNodeService

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def organizations():
    dsn = os.getenv("SAAS_ORG_BOUNDARY_TEST_DSN")
    if not dsn:
        pytest.skip("Use a disposable local PostgreSQL for organization boundary tests")
    url = make_url(dsn)
    assert (url.drivername, url.host, url.username, url.database) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "saas_org_fixture",
        "saas_org_fixture",
    )
    assert url.port is not None and not url.query

    schema = f"saas_org_permissions_{uuid4().hex}"
    control = create_async_engine(url)
    async with control.begin() as db:
        await db.execute(CreateSchema(schema))
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}
    )
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        tables = {
            Base.metadata.tables[name]
            for name in (
                "admin_org_node_permissions",
                "admin_org_scope_targets",
                "admin_role_permissions",
                "tenant_admin_role_permissions",
                "tenant_domains",
                "tenant_org_node_permissions",
                "tenant_org_scope_targets",
                "tenant_plan_permissions",
                "tenant_users",
                "tenant_user_role_permissions",
            )
        }
        required = tables | {
            key.column.table for table in tables for key in table.foreign_keys
        }
        while required != tables:
            tables = required
            required = tables | {
                key.column.table for table in tables for key in table.foreign_keys
            }
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync: Base.metadata.create_all(sync, tables=list(tables))
            )

        grants = [
            Permission(
                id=id_,
                code=f"org-fixture:{id_}",
                name=f"Permission {id_}",
                resource="org-fixture",
                action=f"test-{id_}",
                scope="both",
                type="operation",
            )
            for id_ in (10, 20, 30)
        ]
        async with sessions.begin() as db:
            db.add(TenantPlan(id=2, name="Plan", code="plan", permissions=grants))
            await db.flush()
            db.add(Tenant(id=7, name="Enterprise", code="enterprise", plan_id=2))
            await db.flush()
            db.add(
                TenantAdmin(
                    id=42,
                    tenant_id=7,
                    username="owner",
                    email="owner@example.invalid",
                    password_hash="fixture",
                    is_owner=True,
                )
            )

        yield sessions
    finally:
        await engine.dispose()
        try:
            async with control.begin() as db:
                await db.execute(DropSchema(schema, cascade=True))
        finally:
            await control.dispose()


def _service(db, scope):
    if scope == "tenant":
        return TenantOrgNodeService(db, 7), {"actor_id": 42}
    return AdminOrgNodeService(db), {}


@pytest.mark.parametrize("scope", ["admin", "tenant"])
async def test_existing_grants_survive_parent_revocation_and_reparenting(
    organizations, scope
):
    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        parent = await service.create_org_node(
            "Original parent", permission_ids=[10, 20], **actor
        )
        target = await service.create_org_node(
            "Target parent", permission_ids=[30], **actor
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], **actor
        )
        parent_id, target_id, child_id = parent.id, target.id, child.id

    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        await service.update_org_node(parent_id, {"permission_ids": []}, **actor)
        child = await service.update_org_node(child_id, {"name": "Renamed"}, **actor)
        assert {p.id for p in child.permissions} == {10}

        child = await service.update_org_node(
            child_id, {"parent_id": target_id, "permission_ids": [10, 30]}, **actor
        )
        assert child.parent_id == target_id
        assert {p.id for p in child.permissions} == {10, 30}

        child = await service.update_org_node(child_id, {"permission_ids": []}, **actor)
        assert child.permissions == []

    async with organizations() as db:
        service, actor = _service(db, scope)
        with pytest.raises(BusinessException) as error:
            await service.create_org_node(
                "Out of scope", parent_id=parent_id, permission_ids=[20], **actor
            )
        assert error.value.data == {"forbidden_permission_ids": [20]}


@pytest.mark.parametrize("scope", ["admin", "tenant"])
@pytest.mark.parametrize("method", ["update", "move"])
async def test_moving_an_organization_rewrites_the_subtree_and_keeps_grants(
    organizations, scope, method
):
    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        source = await service.create_org_node("Source", permission_ids=[10], **actor)
        destination = await service.create_org_node(
            "Destination", permission_ids=[20], **actor
        )
        target = await service.create_org_node(
            "Target", parent_id=destination.id, permission_ids=[20], **actor
        )
        node = await service.create_org_node(
            "Moving node", parent_id=source.id, permission_ids=[10], **actor
        )
        child = await service.create_org_node(
            "Child", parent_id=node.id, permission_ids=[10], **actor
        )
        grandchild = await service.create_org_node(
            "Grandchild", parent_id=child.id, permission_ids=[10], **actor
        )
        source_id, destination_id, target_id = source.id, destination.id, target.id
        node_id, child_id, grandchild_id = node.id, child.id, grandchild.id

    for parent_id, prefix, level in (
        (target_id, f"/{destination_id}/{target_id}/", 3),
        (None, "/", 1),
    ):
        async with organizations.begin() as db:
            service, actor = _service(db, scope)
            if method == "update":
                await service.update_org_node(
                    node_id, {"parent_id": parent_id}, **actor
                )
            else:
                await service.move_org_node(node_id, parent_id)

        async with organizations() as db:
            service, _ = _service(db, scope)
            node = await service.get_org_node_detail(node_id)
            assert (node.parent_id, node.path, node.level) == (
                parent_id,
                f"{prefix}{node_id}/",
                level,
            )
            assert {permission.id for permission in node.permissions} == {10}
            descendants = await service.repo.get_descendants(node_id)
            assert [
                (
                    item.id,
                    item.path,
                    item.level,
                    {permission.id for permission in item.permissions},
                )
                for item in descendants
            ] == [
                (child_id, f"{prefix}{node_id}/{child_id}/", level + 1, {10}),
                (
                    grandchild_id,
                    f"{prefix}{node_id}/{child_id}/{grandchild_id}/",
                    level + 2,
                    {10},
                ),
            ]
            assert not await service.repo.get_descendant_ids(source_id)


@pytest.mark.parametrize("scope", ["admin", "tenant"])
async def test_permission_update_preserves_existing_inactive_assignment(
    organizations, scope
):
    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        parent = await service.create_org_node(
            "Parent", permission_ids=[10, 20], **actor
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], **actor
        )
        child_id = child.id
        historical = await db.get(Permission, 10)
        historical.is_enabled = False

    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        await service.update_org_node(child_id, {"permission_ids": [10, 20]}, **actor)

    async with organizations() as db:
        service, _ = _service(db, scope)
        child = await service.get_org_node_detail(child_id)
        assert {p.id: p.is_enabled for p in child.permissions} == {
            10: False,
            20: True,
        }
        detail = (
            tenant_detail(child, can_assign_permissions=True)
            if scope == "tenant"
            else admin_detail(child)
        )
        assert detail.permission_ids == [20]
        assert detail.inactive_permission_ids == [10]


@pytest.mark.parametrize("scope", ["admin", "tenant"])
async def test_new_grant_waits_for_the_parent_write_and_rechecks_after_commit(
    organizations, scope
):
    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        parent = await service.create_org_node(
            "Parent", permission_ids=[10, 20], **actor
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], **actor
        )
        parent_id, child_id = parent.id, child.id

    async with organizations() as revoking, organizations() as assigning:
        service, actor = _service(revoking, scope)
        await service.update_org_node(parent_id, {"permission_ids": []}, **actor)

        rival, actor = _service(assigning, scope)
        rival_pid = await assigning.scalar(select(func.pg_backend_pid()))
        pending = asyncio.create_task(
            rival.update_org_node(child_id, {"permission_ids": [10, 20]}, **actor)
        )
        try:
            async with organizations() as observing:
                async with asyncio.timeout(5):
                    while not await observing.scalar(
                        select(func.cardinality(func.pg_blocking_pids(rival_pid)))
                    ):
                        assert not pending.done()
                        await asyncio.sleep(0.02)
            await revoking.commit()
            with pytest.raises(BusinessException) as error:
                await asyncio.wait_for(pending, 5)
            assert error.value.data == {"forbidden_permission_ids": [20]}
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async with organizations() as db:
        service, _ = _service(db, scope)
        child = await service.get_org_node_detail(child_id)
        assert {p.id for p in child.permissions} == {10}


async def test_tenant_manager_can_add_current_grant_without_regranting_legacy_id(
    organizations,
):
    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        parent = await service.create_org_node(
            "Parent", permission_ids=[10, 20], actor_id=42
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], actor_id=42
        )
        manager = TenantAdmin(
            id=43,
            tenant_id=7,
            username="manager",
            email="manager@example.invalid",
            password_hash="fixture",
            org_node_id=parent.id,
        )
        db.add(manager)
        await db.flush()
        parent.leader_id = manager.id
        parent_id, child_id = parent.id, child.id

    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        await service.update_org_node(parent_id, {"permission_ids": [20]}, actor_id=42)
        updated = await service.update_org_node(
            child_id, {"permission_ids": [10, 20]}, actor_id=43
        )
        assert {p.id for p in updated.permissions} == {10, 20}


@pytest.mark.parametrize("scope", ["admin", "tenant"])
@pytest.mark.parametrize("method", ["update", "move"])
async def test_edit_and_move_share_system_and_parent_type_guards(
    organizations, scope, method
):
    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        destination = await service.create_org_node("Destination", **actor)
        system = await service.create_org_node("System", is_system=True, **actor)
        position = await service.create_org_node("Position", type="position", **actor)
        moving = await service.create_org_node("Moving", **actor)
        system_id, destination_id = system.id, destination.id
        position_id, moving_id = position.id, moving.id

    async with organizations.begin() as db:
        service, actor = _service(db, scope)
        with pytest.raises(BusinessException):
            if method == "update":
                await service.update_org_node(
                    system_id, {"parent_id": destination_id}, **actor
                )
            else:
                await service.move_org_node(system_id, destination_id)

        with pytest.raises(BusinessException):
            if method == "update":
                await service.update_org_node(
                    moving_id, {"parent_id": position_id}, **actor
                )
            else:
                await service.move_org_node(moving_id, position_id)


@pytest.mark.parametrize("actor_id", [42, 43])
async def test_tenant_owner_and_node_manager_can_remove_revoked_legacy_grant(
    organizations, actor_id
):
    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        parent = await service.create_org_node(
            "Parent", permission_ids=[10, 20], actor_id=42
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], actor_id=42
        )
        if actor_id == 43:
            manager = TenantAdmin(
                id=43,
                tenant_id=7,
                username="manager",
                email="manager@example.invalid",
                password_hash="fixture",
                org_node_id=parent.id,
            )
            db.add(manager)
            await db.flush()
            parent.leader_id = manager.id
        child_id = child.id

    async with organizations.begin() as db:
        await db.execute(
            delete(tenant_plan_permissions).where(
                tenant_plan_permissions.c.plan_id == 2,
                tenant_plan_permissions.c.permission_id == 10,
            )
        )

    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        updated = await service.update_org_node(
            child_id, {"permission_ids": [10, 20]}, actor_id=actor_id
        )
        assert {permission.id for permission in updated.permissions} == {10, 20}

    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        updated = await service.update_org_node(
            child_id, {"permission_ids": [20]}, actor_id=actor_id
        )
        assert {permission.id for permission in updated.permissions} == {20}

    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        with pytest.raises(BusinessException):
            await service.update_org_node(
                child_id, {"permission_ids": [10]}, actor_id=actor_id
            )


async def test_tenant_cannot_combine_revoked_grant_cleanup_with_node_deactivation(
    organizations,
):
    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        parent = await service.create_org_node(
            "Parent", permission_ids=[10], actor_id=42
        )
        child = await service.create_org_node(
            "Child", parent_id=parent.id, permission_ids=[10], actor_id=42
        )
        child_id = child.id

    async with organizations.begin() as db:
        await db.execute(
            delete(tenant_plan_permissions).where(
                tenant_plan_permissions.c.plan_id == 2,
                tenant_plan_permissions.c.permission_id == 10,
            )
        )

    async with organizations.begin() as db:
        service = TenantOrgNodeService(db, 7)
        with pytest.raises(BusinessException):
            await service.update_org_node(
                child_id,
                {"permission_ids": [], "is_active": False},
                actor_id=42,
            )
