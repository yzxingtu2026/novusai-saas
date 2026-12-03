"""中文: 验证服务端企微应用解析。 EN: Verify server-side WeCom app resolution."""

import asyncio
from pathlib import Path
from runpy import run_path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.core.config import settings
from app.core.security import encrypt_data
from app.login_provider.runtime import resolve_tenant_wecom_application
from app.login_provider.wecom_provider import WeComLoginProvider
from app.models import Tenant, TenantDomain
from app.models.common.notification_delivery import NotificationDelivery
from app.models.system.plugin import Plugin
from app.models.system.resource_tenant_assignment import ResourceTenantAssignment
from app.repositories.common.notification_delivery_repository import (
    NotificationDeliveryClaimRepository,
)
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


async def _seed_concurrent_application(fixture):
    async with fixture.sessions() as db, db.begin():
        await (await db.connection()).run_sync(_install_login_tables)
        db.add_all(
            [
                Tenant(id=1, name="Fixture tenant", code="fixture-one"),
                TenantDomain(tenant_id=1, domain=_HOST, is_verified=True),
                _plugin(),
                ResourceTenantAssignment(
                    resource_type="plugin", resource_id=4, tenant_id=1
                ),
            ]
        )
        await db.flush()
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
        "UPDATE tenants SET is_active = false WHERE id = 1",
        "UPDATE tenant_domains SET is_verified = false WHERE tenant_id = 1",
    ],
    ids=["revoked_grant", "disabled_tenant", "unverified_domain"],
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
        "UPDATE tenants SET is_active = false WHERE id = 1",
        "UPDATE tenant_domains SET is_verified = false WHERE tenant_id = 1",
    ],
    ids=["app", "revision", "grant", "tenant", "domain"],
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


async def test_revocation_wins_before_final_submission_fence(monkeypatch):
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
            await writer.execute(
                text(
                    "UPDATE resource_tenant_assignments SET is_active = false "
                    "WHERE resource_type = 'plugin' AND tenant_id = 1"
                )
            )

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
