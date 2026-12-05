"""Verify the SaaS tenant administrator grant transaction in owned PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.base_model import Base
from app.exceptions import BusinessException
from app.models import (
    Permission,
    Tenant,
    TenantAdmin,
    TenantAdminRole,
    TenantDomain,
    TenantPlan,
)
from app.services.tenant.grant_authority_service import ROLE_GRANT_PERMISSION
from app.services.tenant.tenant_permission_role_service import (
    TenantPermissionRoleService,
)

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def grants():
    dsn = os.environ.get("SAAS_GRANT_TEST_DSN")
    if not dsn:
        pytest.skip("Explicit disposable SaaS grant PostgreSQL is required")
    url = make_url(dsn)
    assert (url.drivername, url.host, url.username, url.database) == (
        "postgresql+asyncpg",
        "127.0.0.1",
        "saas_role_fixture",
        "saas_174_grants",
    )
    assert url.port is not None and not url.query
    schema = f"saas_174_roles_{uuid4().hex}"
    control = create_async_engine(url)
    async with control.begin() as conn:
        await conn.execute(CreateSchema(schema))
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}
    )
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        tables = {
            model.__table__
            for model in (
                Permission,
                Tenant,
                TenantAdmin,
                TenantAdminRole,
                TenantDomain,
                TenantPlan,
            )
        }
        tables.update(
            Base.metadata.tables[name]
            for name in (
                "tenant_plan_permissions",
                "tenant_admin_role_permissions",
                "tenant_org_node_permissions",
            )
        )
        while True:
            dependencies = {
                key.column.table for table in tables for key in table.foreign_keys
            }
            if dependencies <= tables:
                break
            tables |= dependencies

        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync: Base.metadata.create_all(sync, tables=list(tables))
            )

        assignment = Permission(
            id=101,
            code=ROLE_GRANT_PERMISSION,
            name="Grant role permissions",
            resource="permission_role",
            action="assign_permissions",
            scope="tenant",
            type="operation",
        )
        preview = Permission(
            id=102,
            code="attachment:preview_url",
            name="Preview",
            resource="attachment",
            action="preview_url",
            scope="tenant",
            type="operation",
        )
        async with sessions.begin() as db:
            db.add(
                TenantPlan(
                    id=11,
                    name="Fixture plan",
                    code="fixture",
                    permissions=[assignment, preview],
                )
            )
            await db.flush()
            db.add(
                Tenant(
                    id=22,
                    name="Fixture enterprise",
                    code="fixture",
                    is_active=True,
                    plan_id=11,
                )
            )
            await db.flush()
            db.add_all(
                [
                    TenantAdminRole(
                        id=31,
                        tenant_id=22,
                        name="Grant operator",
                        code="grant",
                        permissions=[assignment, preview],
                    ),
                    TenantAdminRole(
                        id=32,
                        tenant_id=22,
                        name="Editor",
                        code="editor",
                        permissions=[preview],
                    ),
                    TenantAdminRole(
                        id=33,
                        tenant_id=22,
                        name="Target A",
                        code="target-a",
                        permissions=[],
                    ),
                    TenantAdminRole(
                        id=34,
                        tenant_id=22,
                        name="Target B",
                        code="target-b",
                        permissions=[preview],
                        is_active=False,
                    ),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    TenantAdmin(
                        id=41,
                        tenant_id=22,
                        role_id=31,
                        username="grant",
                        password_hash="fixture",
                        email="grant@example.invalid",
                    ),
                    TenantAdmin(
                        id=42,
                        tenant_id=22,
                        role_id=32,
                        username="editor",
                        password_hash="fixture",
                        email="editor@example.invalid",
                    ),
                ]
            )
        yield sessions
    finally:
        await engine.dispose()
        try:
            async with control.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
        finally:
            await control.dispose()


async def test_grants_and_status_changes_commit_in_order(grants):
    async with grants.begin() as first, grants.begin() as second:
        await TenantPermissionRoleService(first, 22).assign_permissions(
            33, [102], actor_id=41
        )
        waiting = asyncio.create_task(
            TenantPermissionRoleService(second, 22).update_permission_role(
                34, {"is_active": True}, actor_id=41
            )
        )
        try:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(waiting), 0.15)
            await first.commit()
            await asyncio.wait_for(waiting, 5)
        finally:
            if not waiting.done():
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)

    async with grants() as db:
        service = TenantPermissionRoleService(db, 22)
        changed = await service.get_by_id(33)
        activated = await service.get_by_id(34)
        assert changed is not None and {p.id for p in changed.permissions} == {102}
        assert activated is not None and activated.is_active


async def test_metadata_editor_can_resave_existing_grants_but_cannot_activate_role(
    grants,
):
    async with grants.begin() as db:
        role = await TenantPermissionRoleService(db, 22).update_permission_role(
            34, {"name": "Updated label", "permission_ids": [102]}, actor_id=42
        )
        assert role.name == "Updated label" and not role.is_active

    async with grants() as db:
        with pytest.raises(BusinessException):
            await TenantPermissionRoleService(db, 22).update_permission_role(
                34, {"is_active": True}, actor_id=42
            )
        await db.commit()

    async with grants() as db:
        role = await TenantPermissionRoleService(db, 22).get_by_id(34)
        assert role is not None and not role.is_active and role.name == "Updated label"
