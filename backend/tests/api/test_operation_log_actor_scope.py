"""Behavioral checks for platform and tenant operation-log detail scope."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.admin.operation_logs import router as admin_router
from app.api.tenant.operation_logs import router as tenant_router
from app.core.base_model import Base
from app.core.deps import (
    get_current_active_admin,
    get_current_active_tenant_admin,
    get_db,
)
from app.core.i18n import set_locale
from app.models import (
    Admin,
    AdminOrgNode,
    AdminRole,
    OperationLog,
    Tenant,
    TenantAdmin,
    TenantAdminRole,
    TenantOrgNode,
    TenantUser,
    TenantUserRole,
)

pytestmark = pytest.mark.behavioral

LOGS = (
    (1, None, "admin", 11, False),
    (2, None, "admin", 12, False),
    (3, None, "admin", 13, False),
    (4, None, "admin", 11, True),
    (5, 1, "tenant_admin", 21, False),
    (6, 1, "tenant_admin", 22, False),
    (7, 1, "tenant_admin", 23, False),
    (8, 1, "tenant_user", 24, False),
    (9, 2, "tenant_admin", 25, False),
    (10, 1, "tenant_admin", 21, True),
    (11, 1, "tenant_user", 21, False),
)


@pytest.fixture
def operation_log_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    models = (
        Admin,
        AdminOrgNode,
        AdminRole,
        OperationLog,
        Tenant,
        TenantAdmin,
        TenantAdminRole,
        TenantOrgNode,
        TenantUser,
        TenantUserRole,
    )
    try:
        relationship_tables = (
            "permissions",
            "admin_org_node_permissions",
            "admin_org_scope_policies",
            "admin_org_scope_targets",
            "tenant_org_node_permissions",
            "tenant_org_scope_policies",
            "tenant_org_scope_targets",
        )
        tables = [model.__table__ for model in models]
        tables.extend(Base.metadata.tables[name] for name in relationship_tables)
        Base.metadata.create_all(engine, tables=tables)
        with Session(engine) as db:
            db.add_all(
                [Tenant(id=i, name=f"Tenant {i}", code=f"tenant-{i}") for i in (1, 2)]
            )
            for node_id, node_path in ((1, "/1/"), (2, "/1/2/"), (3, "/3/")):
                db.add(
                    AdminOrgNode(
                        id=node_id, name=str(node_id), code=str(node_id), path=node_path
                    )
                )
                db.add(
                    TenantOrgNode(
                        id=node_id,
                        tenant_id=1,
                        name=str(node_id),
                        code=str(node_id),
                        path=node_path,
                    )
                )
            for org_id in (1, 2, 3):
                for model, actor_id, kwargs in (
                    (Admin, org_id + 10, {}),
                    (TenantAdmin, org_id + 20, {"tenant_id": 1}),
                ):
                    db.add(
                        model(
                            id=actor_id,
                            org_node_id=org_id,
                            username=f"actor-{actor_id}",
                            email=f"actor-{actor_id}@example.test",
                            password_hash="fixture",
                            **kwargs,
                        )
                    )
            for user_id, org_id in ((21, 3), (24, 2)):
                db.add(
                    TenantUser(
                        id=user_id,
                        tenant_id=1,
                        org_node_id=org_id,
                        username=f"tenant-user-{user_id}",
                        email=f"tenant-user-{user_id}@example.test",
                        password_hash="fixture",
                    )
                )
            for log_id, tenant_id, user_type, user_id, deleted in LOGS:
                db.add(
                    OperationLog(
                        id=log_id,
                        tenant_id=tenant_id,
                        user_type=user_type,
                        user_id=user_id,
                        username=f"{user_type}-{user_id}",
                        module="auth",
                        action="login",
                        path=f"/fixture/{log_id}",
                        method="GET",
                        is_deleted=deleted,
                    )
                )
            db.commit()
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def log_client(operation_log_db):
    def client_for(scope, privileged):
        app = FastAPI()
        app.include_router(admin_router if scope == "admin" else tenant_router)

        @app.middleware("http")
        async def inject_permissions(request, call_next):
            set_locale(request.headers.get("accept-language", "en"))
            request.state.user_permissions = {
                "operation_log:detail",
                "operation_log:list",
            }
            return await call_next(request)

        async def override_db():
            with Session(operation_log_db) as db:

                async def execute(statement):
                    return db.execute(statement)

                yield SimpleNamespace(execute=execute)

        async def override_actor():
            if scope == "admin":
                return SimpleNamespace(id=11, is_super=privileged, org_node_id=1)
            return SimpleNamespace(
                id=21, tenant_id=1, is_owner=privileged, org_node_id=1
            )

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[
            get_current_active_admin
            if scope == "admin"
            else get_current_active_tenant_admin
        ] = override_actor
        return TestClient(app)

    return client_for


@pytest.mark.parametrize(
    ("scope", "privileged", "visible_ids"),
    [
        pytest.param("admin", False, {1, 2}, id="platform-admin"),
        pytest.param("admin", True, {1, 2, 3}, id="platform-super-admin"),
        pytest.param("tenant", False, {5, 6, 8}, id="tenant-admin"),
        pytest.param("tenant", True, {5, 6, 7, 8, 11}, id="tenant-owner"),
    ],
)
def test_operation_log_detail_matches_list_visibility(
    log_client, scope, privileged, visible_ids
):
    with log_client(scope, privileged) as client:
        listing = client.get("/operation-logs")
        assert listing.status_code == 200
        assert {item["id"] for item in listing.json()["data"]["items"]} == visible_ids

        missing = client.get("/operation-logs/1000")
        assert missing.status_code == 404
        details = {
            log_id: client.get(f"/operation-logs/{log_id}") for log_id, *_ in LOGS
        }
        assert {
            log_id: response.status_code for log_id, response in details.items()
        } == {log_id: 200 if log_id in visible_ids else 404 for log_id in details}
        for log_id, response in details.items():
            if log_id in visible_ids:
                assert response.json()["data"]["id"] == log_id
            else:
                assert response.json() == missing.json()


@pytest.mark.parametrize(
    ("owner", "visible_actors"),
    [
        pytest.param(
            False,
            {("tenant_admin", 21), ("tenant_admin", 22), ("tenant_user", 24)},
            id="tenant-admin",
        ),
        pytest.param(
            True,
            {
                ("tenant_admin", 21),
                ("tenant_admin", 22),
                ("tenant_admin", 23),
                ("tenant_user", 21),
                ("tenant_user", 24),
            },
            id="tenant-owner",
        ),
    ],
)
def test_tenant_operator_choices_match_visible_log_actors(
    log_client, owner, visible_actors
):
    with log_client("tenant", owner) as client:
        full = client.get("/operation-logs/operators")
        assert full.status_code == 200
        assert {
            (row["user_type"], row["user_id"]) for row in full.json()["data"]
        } == visible_actors

        paginated = client.get("/operation-logs/operators", params={"page": 1})
        assert paginated.status_code == 200
        data = paginated.json()["data"]
        assert data["total"] == len(visible_actors)
        assert {
            (item["extra"]["user_type"], item["extra"]["user_id"])
            for item in data["items"]
        } == visible_actors

        searched = client.get(
            "/operation-logs/operators",
            params={"page": 1, "user_type": "tenant_user", "search": "tenant_user-21"},
        )
        assert searched.status_code == 200
        data = searched.json()["data"]
        expected = {21} if owner else set()
        assert data["total"] == len(expected)
        assert {item["extra"]["user_id"] for item in data["items"]} == expected
