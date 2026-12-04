"""中文: 验证服务端企微应用解析。 EN: Verify server-side WeCom app resolution."""

import asyncio
import base64
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.schema import CreateTable
from starlette.responses import JSONResponse

from app.api import login_provider_management as management
from app.api.public import public_router
from app.core.config import settings
from app.core.deps import (
    get_current_active_admin,
    get_current_active_tenant_admin,
    get_db,
)
from app.core.security import encrypt_data
from app.exceptions.base import AppException
from app.login_provider.domain_proof import list_domain_proofs, save_domain_proof
from app.login_provider.runtime import resolve_tenant_wecom_application
from app.login_provider.wecom_provider import WeComLoginProvider
from app.middleware import tenant as tenant_middleware
from app.models import Permission, Tenant, TenantDomain
from app.models.common.notification_delivery import NotificationDelivery
from app.models.system.plugin import Plugin
from app.models.system.resource_tenant_assignment import ResourceTenantAssignment
from app.models.tenant.tenant_plan import TenantPlan, tenant_plan_permissions
from app.plugins._extension_registrar import register_all_extensions
from app.plugins.loader import PluginLoader
from app.plugins.registry import ExtensionRegistry
from app.rbac.services.permission_service import PermissionService
from app.rbac.sync import PermissionSyncService
from app.repositories.common.notification_delivery_repository import (
    NotificationDeliveryClaimRepository,
)
from app.services.tenant.tenant_plan_service import TenantPlanService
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
_MODELS = (Plugin, ResourceTenantAssignment, TenantDomain, TenantPlan, Permission)
_HOST = "login.example.test"


def _plugin(**options):
    fields = {
        "id": 4,
        "name": "wecom-admin-login",
        "display_name": "Fixture WeCom",
        "version": "0.1.0",
        "scope": "admin_and_selected_tenants",
        "status": "enabled",
        "granted_capabilities": ["db:own_tables", "http:outbound"],
    }
    return Plugin(**(fields | options))


def _install_login_tables(connection):
    connection.execute(CreateTable(tenant_plan_permissions))
    versions = (
        Path(__file__).resolve().parents[2]
        / "plugins/wecom-admin-login/backend/migrations/versions"
    )
    with Operations.context(MigrationContext.configure(connection)):
        run_path(str(versions / "001_initial.py"))["upgrade"]()
        run_path(str(versions / "002_domain_proof.py"))["upgrade"]()


async def test_domain_proof_migration_preserves_existing_config_and_binding():
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        connection = await db.connection()

        def upgrade_existing(sync_connection):
            versions = (
                Path(__file__).resolve().parents[2]
                / "plugins/wecom-admin-login/backend/migrations/versions"
            )
            with Operations.context(MigrationContext.configure(sync_connection)):
                run_path(str(versions / "001_initial.py"))["upgrade"]()

        await connection.run_sync(upgrade_existing)
        await db.execute(
            text(
                "INSERT INTO px_wecom_admin_login_configs "
                "(side, tenant_id, corp_id, agent_id, secret_ciphertext, "
                "callback_host, revision) VALUES "
                "('admin', NULL, 'wwexisting', '101', 'ciphertext', "
                "'platform.example.test', 'old-revision')"
            )
        )
        await db.execute(
            text(
                "INSERT INTO px_wecom_admin_login_bindings "
                "(side, tenant_id, corp_id, userid, config_revision, admin_id) "
                "VALUES ('admin', NULL, 'wwexisting', 'member', 'old-revision', 9)"
            )
        )

        def upgrade_proof(sync_connection):
            migration = (
                Path(__file__).resolve().parents[2]
                / "plugins/wecom-admin-login/backend/migrations/versions/002_domain_proof.py"
            )
            with Operations.context(MigrationContext.configure(sync_connection)):
                run_path(str(migration))["upgrade"]()

        await connection.run_sync(upgrade_proof)
        config = (
            await db.execute(
                text("SELECT corp_id, revision FROM px_wecom_admin_login_configs")
            )
        ).one()
        binding = (
            await db.execute(
                text(
                    "SELECT userid, config_revision FROM px_wecom_admin_login_bindings"
                )
            )
        ).one()
        assert config == ("wwexisting", "old-revision")
        assert binding == ("member", "old-revision")


async def test_domain_proofs_are_replaced_and_scoped_by_side_and_tenant():
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        await (await db.connection()).run_sync(_install_login_tables)
        await save_domain_proof(
            db,
            "admin",
            None,
            "platform.example.test",
            "WW_verify_12345678.txt",
            b"platform\r\n",
        )
        await save_domain_proof(
            db,
            "tenant",
            1,
            "tenant-one.example.test",
            "WW_verify_12345678.txt",
            b"tenant-one\r\n",
        )
        await save_domain_proof(
            db,
            "tenant",
            2,
            "tenant-two.example.test",
            "WW_verify_12345678.txt",
            b"tenant-two\r\n",
        )
        await save_domain_proof(
            db,
            "tenant",
            1,
            "tenant-one.example.test",
            "WW_verify_87654321.txt",
            b"replacement\r\n",
        )

        platform = await list_domain_proofs(
            db, "admin", None, ["platform.example.test"]
        )
        tenant_one = await list_domain_proofs(
            db, "tenant", 1, ["tenant-one.example.test", "tenant-two.example.test"]
        )
        tenant_two = await list_domain_proofs(
            db, "tenant", 2, ["tenant-one.example.test", "tenant-two.example.test"]
        )
        content_result = await db.execute(
            text(
                "SELECT side, tenant_id, host, filename, content "
                "FROM px_wecom_admin_login_domain_proofs"
            )
        )
        contents = content_result.mappings().all()

        assert [(item["host"], item["filename"]) for item in platform] == [
            ("platform.example.test", "WW_verify_12345678.txt")
        ]
        assert [(item["host"], item["filename"]) for item in tenant_one] == [
            ("tenant-one.example.test", "WW_verify_87654321.txt")
        ]
        assert [(item["host"], item["filename"]) for item in tenant_two] == [
            ("tenant-two.example.test", "WW_verify_12345678.txt")
        ]
        assert {
            (row["side"], row["tenant_id"], row["host"]): row["content"]
            for row in contents
        } == {
            ("admin", None, "platform.example.test"): b"platform\r\n",
            ("tenant", 1, "tenant-one.example.test"): b"replacement\r\n",
            ("tenant", 2, "tenant-two.example.test"): b"tenant-two\r\n",
        }


def _plan_and_permissions():
    return [
        TenantPlan(id=1, code="fixture-plan", name="Fixture plan"),
        Permission(
            id=41,
            code="menu:tenant.plugin_wecom_admin_login_wecom-login-tenant-config",
            name="WeCom menu",
            type="menu",
            scope="tenant",
            resource="menu",
            action="wecom-login-tenant-config",
        ),
        Permission(
            id=42,
            code="plugin.wecom-admin-login.wecom_login_config_tenant:view",
            name="WeCom view",
            type="operation",
            scope="tenant",
            resource="plugin",
            action="view",
            parent_id=41,
        ),
        Permission(
            id=43,
            code="plugin.wecom-admin-login.wecom_login_config_tenant:configure",
            name="WeCom configure",
            type="operation",
            scope="tenant",
            resource="plugin",
            action="configure",
            parent_id=41,
        ),
    ]


async def _grant_plan_permission(db, permission_id=41):
    await db.execute(
        text(
            "INSERT INTO tenant_plan_permissions (plan_id, permission_id) VALUES (1, :id)"
        ),
        {"id": permission_id},
    )


async def test_relocating_wecom_settings_preserves_legacy_menu_plan_authority():
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        await (await db.connection()).run_sync(_install_login_tables)
        db.add_all(
            [
                *_plan_and_permissions(),
                Tenant(id=1, name="Fixture tenant", code="fixture-one", plan_id=1),
                Permission(
                    id=44,
                    code="menu:tenant.tenant_config",
                    name="Settings",
                    type="menu",
                    scope="tenant",
                    resource="menu",
                    action="tenant_config",
                ),
            ]
        )
        await db.flush()
        await _grant_plan_permission(db)
        permission_service = PermissionService(db)
        before = await permission_service._get_tenant_plan_permissions(1)
        assert before[1] == {41, 42, 43}

        manifest = PluginLoader().load_manifest("wecom-admin-login")
        registry = ExtensionRegistry.get_instance()
        try:
            register_all_extensions(
                registry,
                manifest,
                manifest.name,
                menu_overrides={"wecom-login-tenant-config": {"parent": "system_mgmt"}},
            )
            await PermissionSyncService(db).sync_plugin_permissions(manifest.name)
            menu, view, configure = [
                await db.get(Permission, permission_id)
                for permission_id in (41, 42, 43)
            ]
            assert (menu.id, menu.hidden, menu.is_enabled, menu.parent_id) == (
                41,
                True,
                True,
                44,
            )
            assert (view.parent_id, configure.parent_id) == (41, 41)
            after = await permission_service._get_tenant_plan_permissions(1)
            assert after == before
        finally:
            registry.unregister_all(manifest.name)


async def test_denied_tenant_grants_return_without_plugin_tables():
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        assert await resolve_tenant_wecom_application(db, 1) is None
        plugin = _plugin(scope="all_tenants")
        db.add_all([Tenant(id=1, name="Fixture tenant", code="fixture-one"), plugin])
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None

        grant = ResourceTenantAssignment(
            resource_type="plugin", resource_id=4, tenant_id=1, is_active=False
        )
        db.add(grant)
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None

        grant.is_active = True
        plugin.granted_capabilities = ["db:own_tables"]
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None

        plugin.granted_capabilities = ["db:own_tables", "http:outbound"]
        plugin.status = "disabled"
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None

        plugin.status = "enabled"
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None


async def test_resolves_only_enabled_canonical_app_on_verified_tenant_host(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        connection = await db.connection()
        await connection.run_sync(_install_login_tables)
        tenant = Tenant(id=1, name="Fixture tenant", code="fixture-one", plan_id=1)
        domain = TenantDomain(tenant_id=1, domain=_HOST, is_verified=True)
        db.add_all(
            [
                tenant,
                Tenant(id=2, name="Other tenant", code="fixture-two"),
                _plugin(),
                domain,
                TenantDomain(
                    tenant_id=2, domain="other.example.test", is_verified=True
                ),
                TenantDomain(
                    tenant_id=1, domain="platform.example.test", is_verified=True
                ),
                ResourceTenantAssignment(
                    resource_type="plugin", resource_id=4, tenant_id=1
                ),
                *_plan_and_permissions(),
            ]
        )
        await db.flush()
        await _grant_plan_permission(db)
        assert await resolve_tenant_wecom_application(db, 1) is None

        await db.execute(
            text(
                "INSERT INTO px_wecom_admin_login_configs "
                "(side, tenant_id, corp_id, agent_id, secret_ciphertext, "
                "callback_host, enabled, revision) VALUES "
                "('tenant', 1, 'wwfixture1', '101', 'fixture-ciphertext', "
                ":host, true, 'fixture-revision')"
            ),
            {"host": _HOST},
        )
        bundle, config = await resolve_tenant_wecom_application(db, 1)
        assert (bundle.plugin_name, bundle.side, bundle.tenant_id, bundle.host) == (
            "wecom-admin-login",
            "tenant",
            1,
            _HOST,
        )
        assert (config["corp_id"], config["agent_id"], config["revision"]) == (
            "wwfixture1",
            "101",
            "fixture-revision",
        )

        set_host = text(
            "UPDATE px_wecom_admin_login_configs SET callback_host = :host "
            "WHERE tenant_id = 1"
        )
        for invalid_host in (
            "other.example.test",
            "platform.example.test",
            f"{_HOST}:443",
        ):
            await db.execute(set_host, {"host": invalid_host})
            assert await resolve_tenant_wecom_application(db, 1) is None

        await db.execute(set_host, {"host": _HOST})
        domain.is_verified = False
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None
        domain.is_verified = True
        tenant.is_active = False
        await db.flush()
        assert await resolve_tenant_wecom_application(db, 1) is None
        tenant.is_active = True
        await db.flush()
        await db.execute(
            text("UPDATE px_wecom_admin_login_configs SET enabled = false")
        )
        assert await resolve_tenant_wecom_application(db, 1) is None


async def _seed_concurrent_application(fixture, permission_id=41):
    async with fixture.sessions() as db, db.begin():
        await (await db.connection()).run_sync(_install_login_tables)
        db.add_all(
            [
                Tenant(id=1, name="Fixture tenant", code="fixture-one", plan_id=1),
                TenantDomain(tenant_id=1, domain=_HOST, is_verified=True),
                _plugin(),
                ResourceTenantAssignment(
                    resource_type="plugin", resource_id=4, tenant_id=1
                ),
                *_plan_and_permissions(),
            ]
        )
        await db.flush()
        await _grant_plan_permission(db, permission_id)
        await db.execute(
            text(
                "INSERT INTO px_wecom_admin_login_configs "
                "(side, tenant_id, corp_id, agent_id, secret_ciphertext, "
                "callback_host, enabled, revision) VALUES "
                "('tenant', 1, 'wwfixture1', '101', 'fixture-ciphertext', "
                ":host, true, 'fixture-revision')"
            ),
            {"host": _HOST},
        )


async def test_wecom_domain_proof_http_respects_identity_and_live_host_ownership(
    monkeypatch,
):
    platform = "platform.example.test"
    other = "other.example.test"
    first = "WW_verify_12345678.txt"
    second = "WW_verify_87654321.txt"
    raw = b"OriginalToken\r\n"
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", platform)
    monkeypatch.setattr(management, "regular_admin_claims", AsyncMock())
    monkeypatch.setattr(
        management, "check_login_rate_limit", AsyncMock(return_value=None)
    )

    async def permissions(_db, plugin, action, user, role, tenant):
        assert plugin == "wecom-admin-login" and role == "tenant_admin"
        assert tenant in {1, 2}
        return user == 1 or action.endswith(":view")

    async def identity(request: Request):
        role = request.headers.get("x-fixture-role")
        if role == "editor":
            return SimpleNamespace(id=1, is_super=True)
        if role == "viewer":
            return SimpleNamespace(id=2, is_super=False)
        raise HTTPException(401)

    async def app_error(_request: Request, exc: AppException):
        return JSONResponse(exc.to_dict(), status_code=exc.status_code)

    def upload(host, filename, content):
        return {
            "host": host,
            "filename": filename,
            "content_base64": base64.b64encode(content).decode("ascii"),
        }

    def proof_url(host, filename=first, scheme="https"):
        return f"{scheme}://{host}/api/public/login-provider/domain-proof/{filename}"

    monkeypatch.setattr(management, "_check_plugin_permission", permissions)
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        async with fixture.sessions() as db, db.begin():
            db.add_all(
                [
                    Tenant(id=2, name="Other tenant", code="fixture-two", plan_id=1),
                    TenantDomain(tenant_id=2, domain=other, is_verified=True),
                    ResourceTenantAssignment(
                        resource_type="plugin", resource_id=4, tenant_id=2
                    ),
                ]
            )

        monkeypatch.setattr(
            tenant_middleware, "async_session_factory", fixture.sessions
        )

        async def fixture_db():
            async with fixture.sessions() as db:
                yield db

        app = FastAPI()
        app.add_middleware(tenant_middleware.TenantMiddleware)
        app.add_exception_handler(AppException, app_error)
        app.include_router(public_router, prefix="/api/public")
        app.include_router(management.admin_router, prefix="/admin")
        app.include_router(management.tenant_router, prefix="/tenant")
        app.dependency_overrides[get_db] = fixture_db
        app.dependency_overrides[get_current_active_admin] = identity
        app.dependency_overrides[get_current_active_tenant_admin] = identity
        editor = {"x-fixture-role": "editor"}
        viewer = {"x-fixture-role": "viewer"}
        tenant_api = f"https://{_HOST}/tenant/login-provider"
        endpoint = f"{tenant_api}/domain-proof"

        async with AsyncClient(transport=ASGITransport(app=app)) as client:
            body = upload(_HOST, first, raw)
            assert (await client.put(endpoint, json=body)).status_code == 401
            assert (
                await client.put(endpoint, json=body, headers=viewer)
            ).status_code == 403
            rejection = await client.put(
                endpoint, json=upload(other, first, raw), headers=editor
            )
            assert rejection.status_code == 400
            assert rejection.json()["data"] == {"reason": "invalid_callback_domain"}
            rejection = await client.put(
                endpoint, json=upload(_HOST, first, b"<html>"), headers=editor
            )
            assert rejection.status_code == 400
            assert rejection.json()["data"] == {"reason": "invalid_domain_proof"}

            response = await client.put(endpoint, json=body, headers=editor)
            metadata = {
                "host": _HOST,
                "filename": first,
                "url": f"https://{_HOST}/{first}",
            }
            assert response.status_code == 200 and response.json()["data"] == metadata
            response = await client.get(f"{tenant_api}/config", headers=viewer)
            data = response.json()["data"]
            assert data["can_configure"] is False and data["domain_proofs"] == [
                metadata
            ]
            assert data["config"]["secret_set"] is True
            assert "secret_ciphertext" not in data["config"]
            for scheme in ("http", "https"):
                url = proof_url(_HOST, scheme=scheme)
                response = await client.get(url)
                assert (response.status_code, response.content) == (200, raw)
                assert response.headers["content-type"].startswith("text/plain")
                assert response.headers["cache-control"] == "no-store"
                assert response.headers["x-content-type-options"] == "nosniff"
                response = await client.head(url)
                assert (response.status_code, response.content) == (200, b"")
                assert response.headers["content-length"] == str(len(raw))
            assert (await client.get(proof_url(other))).status_code == 404
            assert (await client.get(proof_url(platform))).status_code == 404
            assert (await client.get(proof_url(f"{_HOST}:9443"))).status_code == 404

            platform_endpoint = f"https://{platform}/admin/login-provider/domain-proof"
            assert (
                await client.put(
                    platform_endpoint, json=upload(_HOST, first, raw), headers=editor
                )
            ).status_code == 400
            assert (
                await client.put(
                    platform_endpoint,
                    json=upload(platform, first, b"PlatformToken"),
                    headers=editor,
                )
            ).status_code == 200
            assert (await client.get(proof_url(platform))).content == b"PlatformToken"
            assert (await client.get(proof_url(_HOST))).content == raw

            async with fixture.sessions() as db, db.begin():
                await db.execute(
                    text(
                        "UPDATE tenant_domains SET is_verified = false WHERE domain = :host"
                    ),
                    {"host": _HOST},
                )
            missing = await client.get(proof_url(_HOST))
            assert (missing.status_code, missing.headers["cache-control"]) == (
                404,
                "no-store",
            )

            async with fixture.sessions() as db, db.begin():
                await db.execute(
                    text(
                        "UPDATE tenant_domains SET tenant_id = 2, is_verified = true WHERE domain = :host"
                    ),
                    {"host": _HOST},
                )
            assert (await client.get(proof_url(_HOST))).status_code == 404
            other_endpoint = f"https://{other}/tenant/login-provider/domain-proof"
            response = await client.put(
                other_endpoint,
                json=upload(_HOST, second, b"Replacement"),
                headers=editor,
            )
            assert response.status_code == 200
            assert (
                await client.get(proof_url(_HOST, second))
            ).content == b"Replacement"

            async with fixture.sessions() as db, db.begin():
                await db.execute(
                    text(
                        "UPDATE tenant_domains SET tenant_id = 1 WHERE domain = :host"
                    ),
                    {"host": _HOST},
                )
            assert (await client.get(proof_url(_HOST))).status_code == 404
            assert (await client.get(proof_url(_HOST, second))).status_code == 404
            assert (
                await client.put(endpoint, json=body, headers=editor)
            ).status_code == 200
            async with fixture.sessions() as db, db.begin():
                await TenantPlanService(db).assign_permissions(1, [])
            assert (await client.get(proof_url(_HOST))).status_code == 404
            assert (await client.get(proof_url(platform))).content == b"PlatformToken"


async def test_plan_permission_is_required_and_regrant_changes_grant_stamp(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        async with fixture.sessions() as db, db.begin():
            first = await resolve_tenant_wecom_application(db, 1)
            assert first is not None  # Parent menu grants both configuration actions.
            first_stamp = first[0].grant_stamp

        async with fixture.sessions() as db, db.begin():
            await TenantPlanService(db).assign_permissions(1, [])
        async with fixture.sessions() as db, db.begin():
            assert await resolve_tenant_wecom_application(db, 1) is None

        async with fixture.sessions() as db, db.begin():
            await TenantPlanService(db).assign_permissions(1, [41])
        async with fixture.sessions() as db, db.begin():
            restored = await resolve_tenant_wecom_application(db, 1)
            assert restored is not None
            assert restored[0].grant_stamp != first_stamp

        # A direct operation grant also permits the login provider.
        async with fixture.sessions() as db, db.begin():
            await TenantPlanService(db).assign_permissions(1, [43])
        async with fixture.sessions() as db, db.begin():
            assert await resolve_tenant_wecom_application(db, 1) is not None

        async with fixture.sessions() as db, db.begin():
            await db.execute(
                text("UPDATE tenant_plans SET is_active = false WHERE id = 1")
            )
        async with fixture.sessions() as db, db.begin():
            assert await resolve_tenant_wecom_application(db, 1) is None


@pytest.mark.parametrize(
    "permission_id", [41, 43], ids=["parent-menu", "direct-action"]
)
async def test_recreated_plan_link_changes_grant_stamp(monkeypatch, permission_id):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture, permission_id)
        async with fixture.sessions() as db, db.begin():
            original = await resolve_tenant_wecom_application(db, 1)
            assert original is not None
            await db.execute(
                tenant_plan_permissions.delete().where(
                    tenant_plan_permissions.c.plan_id == 1,
                    tenant_plan_permissions.c.permission_id == permission_id,
                )
            )

        async with fixture.sessions() as db, db.begin():
            assert await resolve_tenant_wecom_application(db, 1) is None
            await _grant_plan_permission(db, permission_id)

        async with fixture.sessions() as db, db.begin():
            restored = await resolve_tenant_wecom_application(db, 1)
            assert restored is not None
            assert restored[0].grant_stamp != original[0].grant_stamp
            assert restored[1]["revision"] == original[1]["revision"]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE px_wecom_admin_login_configs SET enabled = false WHERE tenant_id = 1",
        "UPDATE px_wecom_admin_login_configs SET secret_ciphertext = 'replacement', revision = 'new-revision' WHERE tenant_id = 1",
        "UPDATE px_wecom_admin_login_configs SET callback_host = 'other.example.test' WHERE tenant_id = 1",
    ],
    ids=["disabled_app", "replaced_credentials", "changed_callback_domain"],
)
async def test_application_snapshot_is_rechecked_after_domain_lock(monkeypatch, change):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        snapshot_read = asyncio.Event()
        proceed = asyncio.Event()
        original = WeComLoginProvider.get_config

        async def pause_after_snapshot(db, side, tenant_id):
            config = await original(db, side, tenant_id)
            snapshot_read.set()
            await proceed.wait()
            return config

        monkeypatch.setattr(WeComLoginProvider, "get_config", pause_after_snapshot)

        async def resolve():
            async with fixture.sessions() as db, db.begin():
                return await resolve_tenant_wecom_application(db, 1)

        task = asyncio.create_task(resolve())
        try:
            await asyncio.wait_for(snapshot_read.wait(), 5)
            async with fixture.sessions() as writer, writer.begin():
                await writer.execute(text(change))
            proceed.set()
            assert await asyncio.wait_for(task, 5) is None
        finally:
            proceed.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE resource_tenant_assignments SET is_active = false WHERE resource_type = 'plugin' AND tenant_id = 1",
        "DELETE FROM tenant_plan_permissions WHERE plan_id = 1 AND permission_id = 41",
        "UPDATE permissions SET is_enabled = false WHERE id = 41",
        "UPDATE tenant_plans SET is_active = false WHERE id = 1",
        "UPDATE tenants SET is_active = false WHERE id = 1",
        "UPDATE tenant_domains SET is_verified = false WHERE tenant_id = 1",
    ],
    ids=[
        "revoked_grant",
        "removed_plan_link",
        "disabled_menu",
        "disabled_plan",
        "disabled_tenant",
        "unverified_domain",
    ],
)
async def test_concurrent_revocation_blocks_application_resolution(monkeypatch, change):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        async with fixture.sessions() as writer:
            await writer.begin()
            await writer.execute(text(change))

            async def resolve():
                async with fixture.sessions() as db, db.begin():
                    return await resolve_tenant_wecom_application(db, 1)

            task = asyncio.create_task(resolve())
            try:
                await asyncio.sleep(0.05)
                assert not task.done()
                await writer.commit()
                assert await asyncio.wait_for(task, 5) is None
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                if writer.in_transaction():
                    await writer.rollback()


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE px_wecom_admin_login_configs SET enabled = false WHERE tenant_id = 1",
        "UPDATE px_wecom_admin_login_configs SET revision = 'new-revision' WHERE tenant_id = 1",
        "UPDATE resource_tenant_assignments SET is_active = false WHERE resource_type = 'plugin' AND tenant_id = 1",
        "DELETE FROM tenant_plan_permissions WHERE plan_id = 1 AND permission_id = 41",
        "UPDATE permissions SET is_enabled = false WHERE id = 43",
        "UPDATE tenant_plans SET is_active = false WHERE id = 1",
        "UPDATE tenants SET is_active = false WHERE id = 1",
        "UPDATE tenant_domains SET is_verified = false WHERE tenant_id = 1",
    ],
    ids=["app", "revision", "grant", "plan_link", "action", "plan", "tenant", "domain"],
)
async def test_application_resolution_holds_authority_until_commit(monkeypatch, change):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        async with fixture.sessions() as reader:
            await reader.begin()
            assert await resolve_tenant_wecom_application(reader, 1) is not None

            async def revoke():
                async with fixture.sessions() as writer, writer.begin():
                    await writer.execute(text(change))

            task = asyncio.create_task(revoke())
            try:
                await asyncio.sleep(0.05)
                assert not task.done()
                await reader.commit()
                await asyncio.wait_for(task, 5)
            finally:
                if reader.in_transaction():
                    await reader.rollback()
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE resource_tenant_assignments SET is_active = false "
        "WHERE resource_type = 'plugin' AND tenant_id = 1",
        "DELETE FROM tenant_plan_permissions WHERE plan_id = 1 AND permission_id = 41",
    ],
    ids=["assignment", "plan-link"],
)
async def test_revocation_wins_before_final_submission_fence(monkeypatch, change):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with notification_database(additional_models=_MODELS) as fixture:
        await _seed_concurrent_application(fixture)
        async with fixture.sessions() as db, db.begin():
            delivery = NotificationDelivery(
                template_code="fixture.erp_notice",
                channel="fixture_message",
                tenant_id=1,
                recipient_type="fixture_group",
                recipient_id=24,
                payload_ciphertext=encrypt_data("fictional payload"),
            )
            db.add(delivery)
            await db.flush()
            delivery_id = delivery.id
        claims = NotificationDeliveryClaimRepository(
            fixture.sessions, channels={"fixture_message"}
        )
        claim = await claims.claim(delivery_id)

        async with fixture.sessions() as writer:
            await writer.begin()
            await writer.execute(text(change))

            async def final_check_and_fence():
                async with fixture.sessions() as db, db.begin():
                    resolved = await resolve_tenant_wecom_application(db, 1)
                    if resolved is None:
                        return False
                    await claims.mark_submitting_in_transaction(db, claim)
                    return True

            task = asyncio.create_task(final_check_and_fence())
            try:
                await asyncio.sleep(0.05)
                assert not task.done()
                await writer.commit()
                assert await asyncio.wait_for(task, 5) is False
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                if writer.in_transaction():
                    await writer.rollback()

        async with fixture.sessions() as db:
            row = await db.get(NotificationDelivery, delivery_id)
            assert (row.status, row.submission_started_at) == ("claimed", None)
