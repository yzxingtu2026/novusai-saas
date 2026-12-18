"""Synthetic visibility checks without an external database."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.models.system.operation_log import OperationLog
from app.repositories.system.operation_log_repository import OperationLogRepository
from app.schemas.common.query import FilterOp, FilterRule, QuerySpec
from app.services.system.operation_log_service_parts.operators import (
    _OperationLogOperatorFacade,
)


class AsyncDb:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)


@pytest.fixture
def log_db():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE tenants (id INTEGER PRIMARY KEY)"))
        connection.execute(text("INSERT INTO tenants VALUES (71), (72)"))
        OperationLog.__table__.create(connection)
    with Session(engine) as session:
        session.add_all(
            [
                OperationLog(
                    id=1,
                    tenant_id=None,
                    user_type="admin",
                    user_id=5,
                    username="alice",
                    method="GET",
                    path="/admin/a",
                ),
                OperationLog(
                    id=2,
                    tenant_id=None,
                    user_type="admin",
                    user_id=6,
                    username="bob",
                    method="GET",
                    path="/admin/b",
                ),
                OperationLog(
                    id=3,
                    tenant_id=71,
                    user_type="tenant_admin",
                    user_id=5,
                    username="alice",
                    method="GET",
                    path="/tenant/a",
                ),
                OperationLog(
                    id=4,
                    tenant_id=71,
                    user_type="tenant_user",
                    user_id=5,
                    username="alice-user",
                    method="GET",
                    path="/tenant/u",
                ),
                OperationLog(
                    id=5,
                    tenant_id=71,
                    user_type="tenant_admin",
                    user_id=6,
                    username="bob",
                    method="GET",
                    path="/tenant/b",
                ),
                OperationLog(
                    id=6,
                    tenant_id=72,
                    user_type="tenant_admin",
                    user_id=5,
                    username="alice",
                    method="GET",
                    path="/tenant/other",
                ),
                OperationLog(
                    id=7,
                    tenant_id=71,
                    user_type="tenant_admin",
                    user_id=5,
                    username="deleted",
                    method="GET",
                    path="/tenant/deleted",
                    is_deleted=True,
                ),
            ]
        )
        session.commit()
        yield AsyncDb(session)
    engine.dispose()


def operator_facade(db, repo):
    identity = SimpleNamespace(
        identity_ref=lambda user_type, user_id: (user_type, user_id),
        load_identity_meta_map=AsyncMock(return_value={}),
        serialize_operator_row=lambda row, _meta: {
            "user_id": row.user_id,
            "user_type": row.user_type,
            "username": row.username,
            "nickname": row.nickname,
            "display_name": row.nickname or row.username,
            "avatar": None,
            "org_node_id": None,
            "org_node_name": None,
            "role_name": None,
            "is_active": True,
            "is_leader": False,
            "is_owner": False,
        },
    )
    return _OperationLogOperatorFacade(db, identity, repo)


@pytest.mark.asyncio
async def test_admin_list_detail_and_operator_scope_match(log_db):
    repo = OperationLogRepository(log_db)
    operators = operator_facade(log_db, repo)
    for is_super, expected in [(False, [1]), (True, [1, 2])]:
        filters = repo.admin_visibility_filters(is_super, [5])
        rows, total = await repo.query_admin_logs_with_hierarchy(
            QuerySpec(sort=["id"]), is_super, [5]
        )
        assert [row.id for row in rows] == expected
        assert total == len(expected)
        for log_id in range(1, 8):
            detail = await repo.get_visible_by_id(log_id, filters)
            assert (detail is not None) == (log_id in expected)
        items, count = await operators.get_admin_operators_select(filters, page_size=1)
        assert count == len(expected)
        assert items[0]["extra"]["user_type"] == "admin"


@pytest.mark.asyncio
async def test_tenant_list_detail_operator_search_and_pagination(log_db):
    repo = OperationLogRepository(log_db)
    operators = operator_facade(log_db, repo)
    for is_owner, expected in [(False, [3]), (True, [3, 4, 5])]:
        filters = repo.tenant_visibility_filters(71, is_owner, [5])
        rows, total = await repo.query_tenant_logs_with_hierarchy(
            71, QuerySpec(sort=["id"]), is_owner, [5]
        )
        assert [row.id for row in rows] == expected
        assert total == len(expected)
        for log_id in range(1, 8):
            detail = await repo.get_visible_by_id(log_id, filters)
            assert (detail is not None) == (log_id in expected)
        items, count = await operators.get_tenant_operators_select(
            filters, search="alice", page=1, page_size=1
        )
        assert count == (2 if is_owner else 1)
        assert len(items) == 1
        if is_owner:
            second, second_count = await operators.get_tenant_operators_select(
                filters, search="alice", page=2, page_size=1
            )
            assert len(second) == 1
            assert second_count == count
            users, user_count = await operators.get_tenant_operators_select(
                filters, user_type="tenant_user"
            )
            assert user_count == 1
            assert users[0]["extra"]["user_type"] == "tenant_user"
        else:
            users, user_count = await operators.get_tenant_operators_select(
                filters, user_type="tenant_user"
            )
            assert users == [] and user_count == 0


@pytest.mark.asyncio
async def test_search_counts_only_visible_rows(log_db):
    repo = OperationLogRepository(log_db)
    spec = QuerySpec(
        filters=[FilterRule(field="username", op=FilterOp.ilike, value="alice")],
        size=1,
    )
    rows, total = await repo.query_tenant_logs_with_hierarchy(
        71, spec, is_owner=False, subordinate_user_ids=[5]
    )
    assert [row.id for row in rows] == [3]
    assert total == 1
