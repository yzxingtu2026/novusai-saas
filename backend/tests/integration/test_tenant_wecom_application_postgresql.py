"""中文: 验证服务端企微应用解析。 EN: Verify server-side WeCom app resolution."""

from pathlib import Path
from runpy import run_path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.core.config import settings
from app.login_provider.runtime import resolve_tenant_wecom_application
from app.models import Tenant, TenantDomain
from app.models.system.plugin import Plugin
from app.models.system.resource_tenant_assignment import ResourceTenantAssignment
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
_MODELS = (Plugin, ResourceTenantAssignment, TenantDomain)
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
    migration = (
        Path(__file__).resolve().parents[2]
        / "plugins/wecom-admin-login/backend/migrations/versions/001_initial.py"
    )
    with Operations.context(MigrationContext.configure(connection)):
        run_path(str(migration))["upgrade"]()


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


async def test_resolves_only_enabled_canonical_app_on_verified_tenant_host(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS", "platform.example.test")
    async with (
        notification_database(additional_models=_MODELS) as fixture,
        fixture.sessions() as db,
        db.begin(),
    ):
        connection = await db.connection()
        await connection.run_sync(_install_login_tables)
        tenant = Tenant(id=1, name="Fixture tenant", code="fixture-one")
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
            ]
        )
        await db.flush()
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
