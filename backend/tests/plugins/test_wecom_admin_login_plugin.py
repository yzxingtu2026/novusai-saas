from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.api.shared._plugin_slot_filter import (
    filter_grouped_plugin_slots_by_permission_codes,
)
from app.plugins._extension_registrar import register_all_extensions
from app.plugins.lifecycle import PluginLifecycle
from app.plugins.loader import PluginLoader
from app.plugins.registry import ExtensionRegistry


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


def test_tenant_settings_tab_requires_wecom_action(extension_registry) -> None:
    manifest = PluginLoader().load_manifest("wecom-admin-login")
    register_all_extensions(extension_registry, manifest, manifest.name)
    grouped = extension_registry.get_frontend_slots_grouped(scope="tenant")
    view = "plugin.wecom-admin-login.wecom_login_config_tenant:view"
    configure = "plugin.wecom-admin-login.wecom_login_config_tenant:configure"

    assert not filter_grouped_plugin_slots_by_permission_codes(grouped, set())[
        "settings_tabs"
    ]
    for code in (view, configure):
        visible = filter_grouped_plugin_slots_by_permission_codes(grouped, {code})
        assert [tab["name"] for tab in visible["settings_tabs"]] == [
            "wecom-login-tenant-config"
        ]


@pytest.mark.asyncio
async def test_lifecycle_enable_does_not_auto_grant_to_active_plans(
    extension_registry,
) -> None:
    manifest = PluginLoader().load_manifest("wecom-admin-login")
    register_all_extensions(extension_registry, manifest, manifest.name)
    lifecycle = PluginLifecycle(AsyncMock())

    await lifecycle._auto_grant_plugin_menus_to_plans(manifest.name)

    lifecycle._db.execute.assert_not_awaited()
