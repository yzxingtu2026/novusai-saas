"""Behavioral: plugin lifecycle changes preserve the intended permission grants."""

from unittest.mock import AsyncMock

import pytest
import yaml
from sqlalchemy import select

from app.models import Permission, Plugin, Tenant, TenantAdminRole, TenantPlan
from app.models.auth.tenant_admin_role import tenant_admin_role_permissions
from app.models.tenant.tenant_plan import tenant_plan_permissions
from app.plugins.lifecycle import PluginLifecycle
from app.plugins.loader import PluginLoader
from app.plugins.registry import ExtensionRegistry
from app.services.system.plugin_service import PluginService
from tests.integration.storage_migration_test_support import create_model_tables
from tests.integration.storage_migration_test_support import (
    owned_storage as storage_fixture,
)

owned_storage = storage_fixture
pytestmark = [pytest.mark.behavioral, pytest.mark.asyncio]


@pytest.mark.parametrize("preserve", [False, True])
async def test_disable_lifecycle_keeps_plan_grants_during_archive_mutations(
    owned_storage, monkeypatch, preserve
):
    await create_model_tables(owned_storage, Plugin, Permission, TenantPlan)
    async with owned_storage.engine.begin() as connection:
        await connection.run_sync(tenant_plan_permissions.create)

    async with owned_storage.factory() as db:
        db.add_all(
            [
                Plugin(
                    id=11,
                    name="demo-plugin",
                    display_name="Demo",
                    version="1.0.0",
                    scope="all_tenants",
                    status="enabled",
                ),
                TenantPlan(id=21, code="fixture", name="Fixture plan"),
                Permission(
                    id=31,
                    code="menu:tenant.plugin_demo_plugin_usage",
                    name="Usage",
                    type="menu",
                    scope="tenant",
                    resource="menu",
                    action="usage",
                ),
            ]
        )
        await db.flush()
        await db.execute(
            tenant_plan_permissions.insert().values(plan_id=21, permission_id=31)
        )
        await db.commit()

        lifecycle = PluginLifecycle(db)
        monkeypatch.setattr(lifecycle, "_deactivate_plugin_skill_records", AsyncMock())
        monkeypatch.setattr(lifecycle, "_deactivate_plugin_task_definitions", AsyncMock())
        await lifecycle._disable_impl(11, preserve_plan_grants=preserve)
        await db.commit()

    async with owned_storage.factory() as db:
        assert await db.scalar(select(Plugin.status).where(Plugin.id == 11)) == "disabled"
        assert await db.scalar(
            select(Permission.is_enabled).where(Permission.id == 31)
        ) is False
        grants = (
            await db.execute(
                select(tenant_plan_permissions.c.plan_id, tenant_plan_permissions.c.permission_id)
            )
        ).all()
        assert grants == ([(21, 31)] if preserve else [])


async def test_sync_manifest_keeps_grants_and_retires_removed_permissions(
    owned_storage, tmp_path
):
    await create_model_tables(
        owned_storage, Plugin, Permission, Tenant, TenantAdminRole, TenantPlan
    )
    async with owned_storage.engine.begin() as connection:
        await connection.run_sync(tenant_plan_permissions.create)
        await connection.run_sync(tenant_admin_role_permissions.create)

    name = "manifest-fixture"
    prefix = f"plugin.{name}.reports:"
    manifest_path = tmp_path / name / "plugin.yaml"
    manifest_path.parent.mkdir()
    loader = PluginLoader(tmp_path)

    def write_manifest(actions: list[str]) -> None:
        manifest_path.write_text(
            yaml.safe_dump(
                {
                    "name": name,
                    "version": "1.0.0",
                    "display_name": {"en": "Manifest fixture"},
                    "scope": "admin_and_selected_tenants",
                    "extensions": {
                        "permissions": [
                            {"code": "reports", "scope": "tenant", "actions": actions}
                        ]
                        if actions
                        else []
                    },
                }
            ),
            encoding="utf-8",
        )

    async def permission_rows(db):
        result = await db.execute(
            select(
                Permission.code,
                Permission.id,
                Permission.is_enabled,
                Permission.is_deleted,
            )
        )
        return {
            code: (row_id, enabled, deleted)
            for code, row_id, enabled, deleted in result
        }

    permissions = [
        Permission(
            id=permission_id,
            code=prefix + action,
            name=action,
            type="operation",
            scope="tenant",
            resource=f"plugin.{name}.reports",
            action=action,
            is_enabled=True,
        )
        for permission_id, action in [(31, "view"), (32, "retired")]
    ]
    plan = TenantPlan(code="fixture", name="Fixture plan", permissions=permissions)
    tenant = Tenant(id=22, code="fixture", name="Fixture tenant", tenant_plan=plan)
    write_manifest(["view", "retired"])
    async with owned_storage.factory.begin() as db:
        db.add_all(
            [
                Plugin(
                    id=11,
                    name=name,
                    display_name="Manifest fixture",
                    version="1.0.0",
                    scope="admin_and_selected_tenants",
                    status="enabled",
                    manifest=loader.load_manifest(name).model_dump(),
                ),
                tenant,
            ]
        )
        await db.flush()
        db.add(
            TenantAdminRole(
                tenant_id=tenant.id,
                code="fixture",
                name="Fixture role",
                permissions=permissions,
            )
        )

    registry = ExtensionRegistry.get_instance()
    try:
        async with owned_storage.factory.begin() as db:
            service = PluginService(db)
            service._loader = loader
            write_manifest(["view"])
            await service.sync_manifest(11)
            expected = {
                prefix + "view": (31, True, False),
                prefix + "retired": (32, False, False),
            }
            assert await permission_rows(db) == expected

            await PluginLifecycle(db)._restore_plugin_permissions(
                name, auto_grant_plans=False
            )
            assert await permission_rows(db) == expected

            write_manifest([])
            await service.sync_manifest(11)

        async with owned_storage.factory() as db:
            assert await permission_rows(db) == {
                prefix + "view": (31, False, False),
                prefix + "retired": (32, False, False),
            }
            for grants in (tenant_plan_permissions, tenant_admin_role_permissions):
                ids = await db.scalars(select(grants.c.permission_id))
                assert set(ids) == {31, 32}
    finally:
        registry.unregister_all(name)
