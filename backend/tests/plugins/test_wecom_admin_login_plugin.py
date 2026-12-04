from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.api.shared._plugin_slot_filter import (
    filter_grouped_plugin_slots_by_permission_codes,
)
from app.plugins._extension_registrar import register_all_extensions
from app.plugins.lifecycle import PluginLifecycle
from app.plugins.loader import PluginLoader
from app.plugins.manifest import SettingsTabSchema
from app.plugins.registry import ExtensionRegistry
from app.rbac.registry import permission_registry


@pytest.fixture
def extension_registry():
    ExtensionRegistry.reset()
    registry = ExtensionRegistry.get_instance()
    yield registry
    ExtensionRegistry.reset()


def test_manifest_uses_manual_tenant_entitlement(extension_registry) -> None:
    manifest = PluginLoader().load_manifest("wecom-admin-login")

    assert manifest.extensions.custom[0].type == "tenant_menu_policy"
    assert manifest.extensions.custom[0].data["grant_mode"] == "manual_entitlement"

    register_all_extensions(extension_registry, manifest, manifest.name)

    assert (
        extension_registry.get_plugin_tenant_menu_policy(manifest.name)["grant_mode"]
        == "manual_entitlement"
    )


def test_settings_tabs_and_hidden_legacy_routes_share_wecom_actions(
    extension_registry,
) -> None:
    """Behavioral: register actual manifest, then project settings by access code."""
    manifest = PluginLoader().load_manifest("wecom-admin-login")
    register_all_extensions(
        extension_registry,
        manifest,
        manifest.name,
        menu_overrides={
            "wecom-login-admin-config": {"parent": "system_mgmt"},
            "wecom-login-tenant-config": {"parent": "system_mgmt"},
        },
    )
    grouped = extension_registry.get_frontend_slots_grouped(scope="tenant")
    admin = extension_registry.get_frontend_slots_grouped(scope="admin")
    assert [tab["component"] for tab in admin["settings_tabs"]] == [
        "WeComAdminConfigPage"
    ]
    for side, menus, resource, component in (
        ("admin", admin, "platform_config", "WeComAdminConfigPage"),
        ("tenant", grouped, "tenant_config", "WeComTenantConfigPage"),
    ):
        menu_code = f"menu:{side}.plugin_wecom_admin_login_wecom-login-{side}-config"
        permission = permission_registry.get(menu_code)
        assert permission.parent_code == f"menu:{side}.{resource}"
        assert permission.hidden is True
        assert permission.path == f"/{side}/plugins/wecom-admin-login"
        assert menus["pages"][0]["component"] == component
        assert menus["pages"][0]["path"] == permission.path
        assert menu_code in menus["pages"][0]["access_codes"]

    config = "plugin.wecom-admin-login.wecom_login_config_tenant"
    for action in ("view", "configure"):
        visible = filter_grouped_plugin_slots_by_permission_codes(
            grouped, {f"{config}:{action}"}
        )
        assert [tab["component"] for tab in visible["settings_tabs"]] == [
            "WeComTenantConfigPage"
        ]
        assert [page["path"] for page in visible["pages"]] == [
            "/tenant/plugins/wecom-admin-login"
        ]
        assert [page["component"] for page in visible["pages"]] == [
            "WeComTenantConfigPage"
        ]

    visible = filter_grouped_plugin_slots_by_permission_codes(
        grouped, {"tenant_config:groups"}
    )
    assert visible["settings_tabs"] == []
    assert visible["pages"] == []
    visible = filter_grouped_plugin_slots_by_permission_codes(
        grouped,
        {"menu:tenant.plugin_wecom_admin_login_wecom-login-tenant-config"},
    )
    assert visible["settings_tabs"] == []
    assert [page["path"] for page in visible["pages"]] == [
        "/tenant/plugins/wecom-admin-login"
    ]

    for action in ("view", "configure"):
        visible = filter_grouped_plugin_slots_by_permission_codes(
            admin, {f"plugin.wecom-admin-login.wecom_login_config:{action}"}
        )
        assert [tab["component"] for tab in visible["settings_tabs"]] == [
            "WeComAdminConfigPage"
        ]
        assert [page["component"] for page in visible["pages"]] == [
            "WeComAdminConfigPage"
        ]
    visible = filter_grouped_plugin_slots_by_permission_codes(
        admin,
        {"menu:admin.plugin_wecom_admin_login_wecom-login-admin-config"},
    )
    assert visible["settings_tabs"] == []
    assert [page["path"] for page in visible["pages"]] == [
        "/admin/plugins/wecom-admin-login"
    ]


def test_existing_settings_tab_snapshot_keeps_its_serialized_shape() -> None:
    snapshot = {
        "name": "existing-settings-tab",
        "component": "ExistingTab",
        "title": {"en": "Existing"},
        "scope": "tenant",
    }
    assert SettingsTabSchema.model_validate(snapshot).model_dump() == snapshot


@pytest.mark.asyncio
async def test_lifecycle_enable_does_not_auto_grant_to_active_plans(
    extension_registry,
) -> None:
    manifest = PluginLoader().load_manifest("wecom-admin-login")
    register_all_extensions(extension_registry, manifest, manifest.name)
    lifecycle = PluginLifecycle(AsyncMock())

    await lifecycle._auto_grant_plugin_menus_to_plans(manifest.name)

    lifecycle._db.execute.assert_not_awaited()
