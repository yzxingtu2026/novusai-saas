"""中文: 验证平台企微页签的角色权限。 EN: Verify platform WeCom tab role access."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.admin.plugins import AdminPluginController
from app.core.deps import get_db
from app.core.security import TOKEN_SCOPE_ADMIN, create_access_token
from app.enums.plugin import FrontendSlotTypeEnum
from app.middleware.permission import PermissionMiddleware
from app.models import Admin, Permission
from app.models.auth.admin_role import AdminRole, admin_role_permissions
from app.models.org.admin_org_node import AdminOrgNode, admin_org_node_permissions
from app.models.system.plugin import Plugin
from app.plugins._extension_registrar import register_all_extensions
from app.plugins.loader import PluginLoader
from app.plugins.registry import ExtensionRegistry
from tests.integration.notification_postgres_support import (
    POSTGRES_DSN,
    notification_database,
)

pytestmark = [
    pytest.mark.behavioral,
    pytest.mark.skipif(
        not POSTGRES_DSN, reason="Disposable loopback PostgreSQL required"
    ),
]

_WECOM = "wecom-admin-login"
_WECOM_TAB = "wecom-login-admin-config"
_FIXTURE_PLUGIN = "fixture-plugin"
_FIXTURE_TAB = "fixture-settings"
_FIXTURE_PAGE = "fixture-page"
_SLOTS = "/admin/plugins/slots"
_CATALOG = "/admin/plugins"


def _permission(code: str) -> Permission:
    resource, action = code.split(":", 1)
    return Permission(
        code=code,
        name=action,
        type="operation",
        scope="admin",
        resource=resource,
        action=action,
    )


@pytest.fixture
async def platform_plugin_client(monkeypatch):
    registry = ExtensionRegistry()
    monkeypatch.setattr(ExtensionRegistry, "_instance", registry)
    manifest = PluginLoader().load_manifest(_WECOM)
    register_all_extensions(registry, manifest, _WECOM)
    registry.register_frontend_slot(
        _FIXTURE_PLUGIN,
        FrontendSlotTypeEnum.SETTINGS_TAB.value,
        name=_FIXTURE_TAB,
        scope="admin",
        access_codes=["fixture-plugin:settings"],
    )
    registry.register_frontend_slot(
        _FIXTURE_PLUGIN,
        FrontendSlotTypeEnum.STANDALONE_PAGE.value,
        name=_FIXTURE_PAGE,
        path="/admin/plugins/fixture-plugin/page",
        scope="admin",
        access_codes=["fixture-plugin:open"],
    )
    monkeypatch.setattr(
        "app.core.security.is_token_revoked", AsyncMock(return_value=False)
    )

    models = (AdminRole, AdminOrgNode, Permission, Plugin)
    async with notification_database(additional_models=models) as fixture:
        monkeypatch.setattr(
            "app.middleware.permission.async_session_factory", fixture.sessions
        )

        async def fixture_db():
            async with fixture.sessions() as db:
                yield db

        app = FastAPI()
        app.add_middleware(PermissionMiddleware)
        app.include_router(AdminPluginController.get_router(), prefix="/admin")
        app.dependency_overrides[get_db] = fixture_db

        view = _permission("plugin.wecom-admin-login.wecom_login_config:view")
        configure = _permission("plugin.wecom-admin-login.wecom_login_config:configure")
        settings = _permission("fixture-plugin:settings")
        open_page = _permission("fixture-plugin:open")
        catalog = _permission("plugin:list")
        grants = {
            "view": [view],
            "configure": [configure],
            "other_plugin": [settings, open_page],
            "plugin_manager": [settings, open_page, catalog],
            "no_plugin": [],
        }
        headers = {}
        async with fixture.sessions.begin() as db:
            connection = await db.connection()
            await connection.run_sync(admin_role_permissions.create)
            await connection.run_sync(admin_org_node_permissions.create)
            wecom = Plugin(
                name=_WECOM,
                display_name="Fixture WeCom",
                version="0.1.0",
                scope="admin_and_selected_tenants",
                status="enabled",
                granted_capabilities=["db:own_tables", "http:outbound"],
            )
            db.add_all(
                [
                    wecom,
                    Plugin(
                        name=_FIXTURE_PLUGIN,
                        display_name="Fixture Plugin",
                        version="0.1.0",
                        scope="admin_only",
                        status="enabled",
                    ),
                ]
            )
            admins = {
                name: Admin(
                    username=name,
                    email=f"{name}@example.test",
                    password_hash="unused-by-token-auth",
                    role=AdminRole(name=name, code=name, permissions=permissions),
                )
                for name, permissions in grants.items()
            }
            db.add_all(admins.values())
            await db.flush()
            for name, admin in admins.items():
                token, _ = create_access_token(admin.id, TOKEN_SCOPE_ADMIN)
                headers[name] = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://platform.example.test"
        ) as client:
            yield client, headers, fixture.sessions, wecom.id


async def test_platform_slot_route_preserves_plugin_roles_without_management_access(
    platform_plugin_client,
):
    client, headers, _, _ = platform_plugin_client
    assert (await client.get(_SLOTS)).status_code == 401

    for role, tab_names, page_names in (
        ("view", [_WECOM_TAB], []),
        ("configure", [_WECOM_TAB], []),
        ("other_plugin", [_FIXTURE_TAB], [_FIXTURE_PAGE]),
        ("plugin_manager", [_FIXTURE_TAB], [_FIXTURE_PAGE]),
        ("no_plugin", [], []),
    ):
        response = await client.get(_SLOTS, headers=headers[role])
        assert response.status_code == 200, role
        slots = response.json()["data"]
        assert [tab["name"] for tab in slots["settings_tabs"]] == tab_names, role
        assert [page["name"] for page in slots["pages"]] == page_names, role

    for role in ("view", "configure", "other_plugin", "no_plugin"):
        response = await client.get(_CATALOG, headers=headers[role])
        assert response.status_code == 403, role

    response = await client.get(_CATALOG, headers=headers["plugin_manager"])
    assert response.status_code == 200
    assert {item["name"] for item in response.json()["data"]["items"]} == {
        _FIXTURE_PLUGIN,
        _WECOM,
    }


@pytest.mark.parametrize(
    "runtime_override",
    [
        {"status": "disabled"},
        {"scope": "selected_tenants"},
        {"granted_capabilities": ["db:own_tables"]},
    ],
    ids=["disabled", "tenant-only", "capability-revoked"],
)
async def test_platform_slot_route_hides_unavailable_wecom(
    platform_plugin_client, runtime_override
):
    client, headers, sessions, wecom_id = platform_plugin_client
    async with sessions.begin() as db:
        wecom = await db.get(Plugin, wecom_id)
        for name, value in runtime_override.items():
            setattr(wecom, name, value)

    response = await client.get(_SLOTS, headers=headers["view"])
    assert response.status_code == 200
    slots = response.json()["data"]
    assert slots["settings_tabs"] == []
    assert slots["pages"] == []
