"""中文: 用真实仓储验证历史日志支持按显示名称筛选。
EN: Behavioral PostgreSQL coverage for display-aligned historical log filters.
"""

import os
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.models  # noqa: F401
from app.core.i18n import get_locale, set_locale, translate
from app.models.system.operation_log import OperationLog
from app.repositories.system.operation_log_repository import OperationLogRepository
from app.schemas.common.query import FilterOp, FilterRule, QuerySpec
from app.schemas.system.operation_log import (
    OperationLogListResponse,
    OperationLogResponse,
)

_DSN = os.getenv("OPERATION_LOG_SEARCH_POSTGRES_DSN")
pytestmark = [
    pytest.mark.behavioral,
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="Disposable operation-log PostgreSQL required"),
]


@pytest_asyncio.fixture
async def log_sessions():
    url = make_url(_DSN)
    if (
        url.drivername != "postgresql+asyncpg"
        or url.host != "127.0.0.1"
        or url.port is None
        or url.database != "saas_oplog_search_fixture"
        or url.username != "saas_oplog_reader"
        or url.query
    ):
        raise ValueError("Only the named disposable operation-log fixture is allowed")

    schema = "oplog_search_" + uuid4().hex
    control = create_async_engine(url, poolclass=NullPool)
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with control.begin() as connection:
            capabilities = (
                await connection.execute(
                    text(
                        "SELECT rolsuper, rolbypassrls FROM pg_roles "
                        "WHERE rolname = current_user"
                    )
                )
            ).one()
            assert tuple(capabilities) == (False, False)
            await connection.execute(CreateSchema(schema))

        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text("CREATE TABLE tenants (id integer PRIMARY KEY)")
                )
                await connection.execute(text("INSERT INTO tenants VALUES (71), (72)"))
                await connection.run_sync(OperationLog.__table__.create)
            yield async_sessionmaker(engine)
        finally:
            async with control.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()
        await control.dispose()


def _log(
    row_id,
    *,
    module=None,
    resource=None,
    path="/tenant/preferences/appearance",
    action="query",
    tenant=71,
    actor=7102,
    deleted=False,
):
    return {
        "id": row_id,
        "module": module,
        "resource": resource,
        "path": path,
        "action": action,
        "tenant_id": tenant,
        "user_type": "admin" if tenant is None else "tenant_admin",
        "user_id": actor,
        "method": "GET",
        "is_deleted": deleted,
    }


@pytest.mark.parametrize("locale", ["zh_CN", "en"])
async def test_operation_log_search_matches_visible_labels(log_sessions, locale):
    preferences = [
        _log(101),
        _log(102, resource="preferences:list", path="/tenant/files/fixture"),
        _log(103, module="preference", path="/tenant/files/fixture"),
        _log(104, module="w"),
        _log(105, module="attachment"),
        _log(106, actor=7104),
        _log(107, tenant=72),
        _log(108, deleted=True),
        _log(
            109,
            module="\t\u00a0",
            resource="api:query",
            path="/tenant/preferences/appearance",
        ),
        _log(110, path="/tenant/custom-obsolete-records/1"),
        _log(111, path="/TENANT/v2//123/{id}/PREFERENCES/appearance"),
    ]
    action = "chunk_complete"
    attachment_path = "/api/public/attachments/fixture/chunk-complete"
    actions = [
        _log(201, path=attachment_path, action=action),
        _log(202, resource=f"attachment:{action}", action=action),
        _log(203, module="attachment", action=action),
        _log(204, module="notification", path=attachment_path, action=action),
        _log(205, module="organization", action="list"),
    ]
    platform = [
        _log(301, tenant=None, actor=901, path="/admin/preferences/appearance"),
        _log(302, tenant=None, actor=902, path="/admin/preferences/appearance"),
        _log(303, tenant=None, actor=901, path="/admin/files/fixture", action=action),
        _log(304, tenant=None, actor=901, path="/admin/files/"),
    ]
    async with log_sessions() as session, session.begin():
        await session.execute(
            OperationLog.__table__.insert(), [*preferences, *actions, *platform]
        )

    old_locale = get_locale()
    set_locale(locale)
    try:
        module_label = translate("enum.log_module.preference")
        action_label = translate("action.attachment.chunk_complete")
        common_action = translate("enum.operation.list")
        async with log_sessions() as session:
            repo = OperationLogRepository(session)

            async def search(
                field=None, term=None, *, op=FilterOp.ilike, size=100, admin=False
            ):
                filters = [FilterRule(field=field, op=op, value=term)] if field else []
                spec = QuerySpec(filters=filters, sort=["id"], size=size)
                if admin:
                    return await repo.query_admin_logs_with_hierarchy(
                        spec, is_super=False, subordinate_user_ids=[901]
                    )
                return await repo.query_tenant_logs_with_hierarchy(
                    71, spec, is_owner=False, subordinate_user_ids=[7102]
                )

            displayed, _ = await search()
            module_ids = [
                row.id
                for row in displayed
                if OperationLogListResponse.from_model(row).module_label == module_label
            ]
            assert module_ids == [101, 102, 103, 109, 111]
            module_rows, total = await search("module", module_label)
            assert [row.id for row in module_rows] == module_ids
            assert total == 5
            page, page_total = await search("module", module_label, size=1)
            assert [row.id for row in page] == [101]
            assert page_total == total
            exact, exact_total = await search("module", "preference", op=FilterOp.eq)
            assert ([row.id for row in exact], exact_total) == ([103], 1)
            assert await search("module", "PREFERENCE", op=FilterOp.like) == ([], 0)
            fallback, fallback_total = await search("module", "custom_obsolete_record")
            assert ([row.id for row in fallback], fallback_total) == ([110], 1)
            assert await search("module", "%") == ([], 0)

            action_rows, action_total = await search("action", action_label)
            assert ([row.id for row in action_rows], action_total) == (
                [201, 202, 203],
                3,
            )
            assert all(
                OperationLogListResponse.from_model(row).action_label
                == OperationLogResponse.from_model(row).action_label
                == action_label
                for row in action_rows
            )
            common, common_total = await search("action", common_action)
            assert ([row.id for row in common], common_total) == ([205], 1)
            raw_actions, raw_total = await search("action", action, op=FilterOp.eq)
            assert ([row.id for row in raw_actions], raw_total) == (
                [201, 202, 203, 204],
                4,
            )
            assert await search("action", action.upper(), op=FilterOp.like) == ([], 0)

            admin_module, admin_total = await search("module", module_label, admin=True)
            assert ([row.id for row in admin_module], admin_total) == ([301], 1)
            admin_actions, admin_action_total = await search(
                "action", action_label, admin=True
            )
            assert ([row.id for row in admin_actions], admin_action_total) == ([303], 1)
            trailing_path, trailing_total = await search("module", "file", admin=True)
            assert ([row.id for row in trailing_path], trailing_total) == ([304], 1)
    finally:
        set_locale(old_locale)
