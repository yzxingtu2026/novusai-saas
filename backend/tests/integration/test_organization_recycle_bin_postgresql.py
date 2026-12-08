"""Behavioral verification of platform and tenant organization recycling in PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import Request
from sqlalchemy import select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.models  # noqa: F401 -- register ORM relationships
from app.api.admin import recycle_bin as admin_recycle
from app.api.shared import recycle_bin_registry as registry
from app.core.base_model import Base, utc_now
from app.enums.common import DeleteLevelEnum, RecycleStageEnum
from app.models.org.admin_org_node import AdminOrgNode
from app.models.org.tenant_org_node import TenantOrgNode
from app.models.system.admin import Admin
from app.models.tenant.tenant import Tenant
from app.models.tenant.tenant_admin import TenantAdmin
from app.models.tenant.tenant_user import TenantUser
from app.schemas.common.query import QuerySpec
from app.services.system.admin_org_node_service import AdminOrgNodeService
from app.services.tenant.tenant_org_node_service import TenantOrgNodeService
from app.tasks import recycle_bin as cleanup

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]
TENANT_ID = 77
PLATFORM_NODE_ID = 20
TENANT_NODE_ID = 30
MODULE = RecycleStageEnum.MODULE.value
GLOBAL = RecycleStageEnum.GLOBAL.value


@pytest_asyncio.fixture
async def session_factory():
    raw_url = os.getenv("NOVUSAI_RECYCLE_BIN_TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("Set NOVUSAI_RECYCLE_BIN_TEST_DATABASE_URL to a disposable PG")
    url = make_url(raw_url)
    assert url.drivername == "postgresql+asyncpg" and url.host == "127.0.0.1"
    assert (url.database or "").endswith("_audit")
    schema = f"verify_organization_recycle_{uuid4().hex}"
    control = create_async_engine(url, poolclass=NullPool)
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {"search_path": schema, "statement_timeout": "10000"}
        },
    )
    tables = {
        model.__table__
        for model in (
            AdminOrgNode,
            TenantOrgNode,
            Admin,
            Tenant,
            TenantAdmin,
            TenantUser,
        )
    }
    created = False
    try:
        async with control.begin() as db:
            assert await db.scalar(text("SELECT current_database()")) == url.database
            assert (
                await db.scalar(
                    text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
                )
                is False
            )
            await db.execute(CreateSchema(schema))
            created = True
        while True:
            required = {
                fk.column.table for table in tables for fk in table.foreign_keys
            }
            for mapper in Base.registry.mappers:
                if mapper.local_table in tables:
                    for relation in mapper.relationships:
                        if relation.lazy in {"selectin", "joined"}:
                            required.add(relation.mapper.local_table)
                            if relation.secondary is not None:
                                required.add(relation.secondary)
            if required <= tables:
                break
            tables.update(required)
        async with engine.begin() as db:
            await db.run_sync(
                lambda conn: Base.metadata.create_all(conn, tables=tables)
            )
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        if created:
            async with control.begin() as db:
                await db.execute(DropSchema(schema, cascade=True, if_exists=True))
        await control.dispose()


def platform_request(permission):
    request = Request({"type": "http", "query_string": b""})
    request.state.user_permissions = {permission}
    return request


async def seed(session_factory):
    async with session_factory.begin() as db:
        db.add(Tenant(id=TENANT_ID, name="Design test tenant", code="design-recycle"))
        await db.flush()
        db.add_all(
            [
                AdminOrgNode(
                    id=PLATFORM_NODE_ID,
                    name="Platform fixture",
                    code="platform-fixture",
                ),
                TenantOrgNode(
                    id=TENANT_NODE_ID,
                    tenant_id=TENANT_ID,
                    name="Tenant fixture",
                    code="tenant-fixture",
                ),
            ]
        )


def isolate_cleanup(monkeypatch, session_factory):
    registry_lookup = cleanup.get_cleanup_module_codes_for_side
    monkeypatch.setattr(
        cleanup,
        "get_cleanup_module_codes_for_side",
        lambda side: [
            code
            for code in registry_lookup(side)
            if code in ("admin_org_nodes", "tenant_org_nodes")
        ],
    )
    monkeypatch.setattr(cleanup, "_task_async_session", session_factory)
    monkeypatch.setattr(cleanup, "_BATCH_SIZE", 1)


@pytest.mark.parametrize(
    ("code", "side", "owner", "record_id"),
    [
        ("admin_org_nodes", "admin", None, PLATFORM_NODE_ID),
        ("tenant_org_nodes", "tenant", TENANT_ID, TENANT_NODE_ID),
    ],
)
async def test_real_organization_transfer_platform_list_and_restore(
    session_factory, code, side, owner, record_id
):
    await seed(session_factory)
    actor = SimpleNamespace(id=1)
    read_request = platform_request("recycle_bin:read")
    async with session_factory() as db:
        local = TenantOrgNodeService(db, owner) if owner else AdminOrgNodeService(db)
        assert await local.delete(record_id) is True
        await db.commit()
        assert (
            await local.count_deleted(
                delete_level=registry.get_delete_scope(side), recycle_stage=MODULE
            )
            == 1
        )
        assert (
            await local.count_deleted(
                delete_level=registry.get_delete_scope(side), recycle_stage=GLOBAL
            )
            == 0
        )
        if owner:
            foreign = TenantOrgNodeService(db, owner + 1)
            assert await foreign.promote_to_global(record_id) is None
        assert (await local.promote_to_global(record_id)).id == record_id
        await db.commit()
        assert (
            await local.count_deleted(
                delete_level=registry.get_delete_scope(side), recycle_stage=GLOBAL
            )
            == 1
        )
        assert code in registry.build_module_metadata("admin")
        total_bin = await admin_recycle.recycle_bin_list(
            read_request, db, actor, QuerySpec(), module=code
        )
        assert total_bin["data"]["total"] == 1
        row = total_bin["data"]["items"][0]
        assert row["id"] == record_id and row["recycle_stage"] == GLOBAL
        if owner:
            assert (
                row["tenant_id"] == owner and row["tenant_name"] == "Design test tenant"
            )
        result = await admin_recycle.recycle_bin_restore(
            platform_request("recycle_bin:delete"), db, actor, code, record_id
        )
        assert result["code"] == 0
        restored = await local.get_by_id(record_id)
        assert restored.id == record_id and restored.is_deleted is False


async def test_failed_candidate_does_not_block_other_expired_rows(
    session_factory, monkeypatch
):
    await seed(session_factory)
    async with session_factory.begin() as db:
        db.add(TenantOrgNode(id=31, tenant_id=TENANT_ID, name="Next", code="next"))
        await db.flush()
        threshold = utc_now() - timedelta(days=31)
        await db.execute(
            update(TenantOrgNode).values(
                is_deleted=True,
                delete_level=DeleteLevelEnum.TENANT.value,
                recycle_stage=MODULE,
                deleted_at=threshold,
            )
        )
        await db.execute(
            update(AdminOrgNode).values(
                is_deleted=True,
                delete_level=DeleteLevelEnum.ADMIN.value,
                recycle_stage=GLOBAL,
                deleted_at=threshold,
                promoted_to_global_at=threshold,
            )
        )
        await db.execute(
            text(
                "ALTER TABLE tenant_org_nodes ADD CONSTRAINT organization_fixture_block"
                " CHECK (id <> 30 OR recycle_stage <> 'global')"
            )
        )

    isolate_cleanup(monkeypatch, session_factory)
    outcome = await cleanup._run_cleanup(
        module_retention_days=30, global_retention_days=30
    )
    assert outcome["promote_details"] == {"tenant:tenant_org_nodes": 1}
    assert outcome["promotion_failures"] == {"tenant:tenant_org_nodes": 1}
    assert outcome["delete_details"] == {"admin:admin_org_nodes": 1}
    assert outcome["deletion_failures"] == {}
    async with session_factory() as db:
        assert (await db.get(TenantOrgNode, 30)).recycle_stage == MODULE
        assert (await db.get(TenantOrgNode, 31)).recycle_stage == GLOBAL
        assert await db.get(AdminOrgNode, PLATFORM_NODE_ID) is None


async def test_cleanup_does_not_wait_for_locked_organization_rows(
    session_factory, monkeypatch
):
    await seed(session_factory)
    isolate_cleanup(monkeypatch, session_factory)
    old = utc_now() - timedelta(days=31)
    async with session_factory.begin() as db:
        db.add(TenantOrgNode(id=31, tenant_id=TENANT_ID, name="Next", code="next"))
        await db.flush()
        await db.execute(
            update(TenantOrgNode).values(
                is_deleted=True,
                delete_level=DeleteLevelEnum.TENANT.value,
                recycle_stage=MODULE,
                deleted_at=old,
            )
        )

    async with session_factory.begin() as blocker:
        assert (
            await blocker.scalar(
                select(TenantOrgNode.id).where(TenantOrgNode.id == 30).with_for_update()
            )
            == 30
        )
        outcome = await asyncio.wait_for(
            cleanup._run_cleanup(module_retention_days=30, global_retention_days=30),
            timeout=3,
        )
        assert outcome["promote_details"] == {"tenant:tenant_org_nodes": 1}

    async with session_factory() as db:
        assert (await db.get(TenantOrgNode, 30)).recycle_stage == MODULE
        assert (await db.get(TenantOrgNode, 31)).recycle_stage == GLOBAL


@pytest.mark.parametrize("stage", [MODULE, GLOBAL])
async def test_cleanup_rechecks_each_retention_deadline(
    session_factory, monkeypatch, stage
):
    await seed(session_factory)
    isolate_cleanup(monkeypatch, session_factory)
    now = utc_now()
    old = now - timedelta(days=31)
    recent = now - timedelta(days=6)
    async with session_factory.begin() as db:
        await db.execute(
            update(TenantOrgNode)
            .where(TenantOrgNode.id == TENANT_NODE_ID)
            .values(
                is_deleted=True,
                delete_level=DeleteLevelEnum.TENANT.value,
                recycle_stage=stage,
                deleted_at=old,
                promoted_to_global_at=old if stage == GLOBAL else None,
            )
        )

    fetch = cleanup._fetch_expired_rows

    async def refresh_expiration_after_selection(*args, **kwargs):
        rows = await fetch(*args, **kwargs)
        if rows and kwargs["module_code"] == "tenant_org_nodes":
            timestamp = "deleted_at" if stage == MODULE else "promoted_to_global_at"
            async with session_factory.begin() as writer:
                await writer.execute(
                    update(TenantOrgNode)
                    .where(TenantOrgNode.id == TENANT_NODE_ID)
                    .values({timestamp: recent})
                )
        return rows

    monkeypatch.setattr(
        cleanup, "_fetch_expired_rows", refresh_expiration_after_selection
    )
    outcome = await cleanup._run_cleanup(
        module_retention_days=30, global_retention_days=30
    )
    assert outcome["total_promoted"] == outcome["total_deleted"] == 0
    async with session_factory() as db:
        row = await db.get(TenantOrgNode, TENANT_NODE_ID)
        assert row.recycle_stage == stage
        assert (
            row.deleted_at if stage == MODULE else row.promoted_to_global_at
        ) == recent
