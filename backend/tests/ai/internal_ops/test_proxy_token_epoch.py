"""Test type: behavioral. Check signed proxy claims and the local tenant-admin API."""

import asyncio
import json
from contextlib import asynccontextmanager
from contextvars import Context
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app.ai.internal_ops.catalog import InternalOperation
from app.ai.internal_ops.proxy_token import issue_ai_proxy_token
from app.ai.internal_ops.tools import (
    TOOL_INVOKE_OPERATION,
    build_internal_ops_tool_definitions,
)
from app.ai.tools.executors import internal_api_executor
from app.ai.tools.executors.internal_api_executor import InternalApiExecutor
from app.ai.tools.types import ExecutionContext
from app.core.deps import ActiveTenantAdmin, DbSession, get_db
from app.core.security import (
    TENANT_ADMIN_SESSION_EPOCH_CLAIM,
    TENANT_SESSION_EPOCH_CLAIM,
    TOKEN_SCOPE_TENANT_ADMIN,
    _decode_token_no_blacklist,
    create_access_token,
)
from app.enums.common import UserRoleEnum
from app.middleware import permission
from app.middleware.tenant import TenantContext
from app.models import Tenant, TenantAdmin, TenantDomain
from app.rbac.services.permission_service import PermissionService

pytestmark = pytest.mark.behavioral
_TENANT_ROLES = (UserRoleEnum.TENANT_ADMIN.value, UserRoleEnum.TENANT_USER.value)
_FIXTURE_API = "https://tenant.fixture.invalid"
_READ_PATH = "/fixture/record"
_READ_PERMISSION = "fixture:read"


@pytest.mark.parametrize("user_role", _TENANT_ROLES)
def test_tenant_proxy_token_requires_a_current_epoch(user_role):
    with pytest.raises(ValueError, match="tenant_session_epoch"):
        issue_ai_proxy_token(
            user_id=19,
            user_role=user_role,
            tenant_id=7,
            agent_id=11,
            conversation_id=13,
        )


def test_tenant_admin_proxy_requires_the_authenticated_employee_epoch():
    with pytest.raises(ValueError, match="tenant_admin_session_epoch"):
        issue_ai_proxy_token(
            user_id=19,
            user_role=UserRoleEnum.TENANT_ADMIN.value,
            tenant_id=7,
            agent_id=11,
            conversation_id=13,
            tenant_session_epoch=5,
        )


@pytest.mark.parametrize("epoch", [0, 5, None])
async def test_tenant_user_request_carries_only_the_queried_tenant_epoch(
    monkeypatch, epoch
):
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: epoch)
    claims_seen = []
    real_client = httpx.AsyncClient

    def endpoint(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/fixture"
        token = request.headers["Authorization"].removeprefix("Bearer ")
        claims = _decode_token_no_blacklist(token)
        assert TENANT_ADMIN_SESSION_EPOCH_CLAIM not in claims
        claims_seen.append(
            (
                claims["sub"],
                claims["scope"],
                claims["tenant_id"],
                claims.get(TENANT_SESSION_EPOCH_CLAIM),
                claims["ai_proxy"]["on_behalf_of"],
            )
        )
        return httpx.Response(200, json={"success": True})

    def client_for_fixture(**_kwargs):
        return real_client(
            base_url="http://self.fixture.invalid",
            transport=httpx.MockTransport(endpoint),
            trust_env=False,
        )

    monkeypatch.setattr(internal_api_executor.httpx, "AsyncClient", client_for_fixture)
    result = await InternalApiExecutor()._perform_http_call(
        tool_call_id="fixture-call",
        context=ExecutionContext(
            tenant_id=7,
            agent_id=11,
            user_id=19,
            user_role=UserRoleEnum.TENANT_USER.value,
            db=db,
        ),
        op=SimpleNamespace(method="GET", operation_id="fixture.read"),
        resolved_path="/fixture",
        query_params={},
        body=None,
    )

    if epoch is None:
        assert result.success is False
        assert (
            result.error == "Internal API call denied: tenant session validation failed"
        )
        assert claims_seen == []
    else:
        assert result.success is True
        assert json.loads(result.output)["body"] == {"success": True}
        assert claims_seen == [("19", UserRoleEnum.TENANT_USER.value, 7, epoch, 19)]


@pytest.fixture
def tenant_proxy_fixture(monkeypatch):
    engine = create_engine("sqlite://")
    Tenant.__table__.create(engine)
    TenantAdmin.__table__.create(engine)
    TenantDomain.__table__.create(engine)

    @asynccontextmanager
    async def database_session():
        with Session(engine) as session:

            async def execute(statement):
                return session.execute(statement)

            yield SimpleNamespace(execute=execute)

    async def request_db():
        async with database_session() as db:
            yield db

    monkeypatch.setattr(permission, "async_session_factory", database_session)
    monkeypatch.setattr(
        "app.core.security.is_token_revoked", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        PermissionService,
        "get_tenant_admin_permissions",
        AsyncMock(return_value={_READ_PERMISSION}),
    )
    monkeypatch.setattr(
        permission.OrgAuthorityResolver,
        "resolve_tenant_admin",
        AsyncMock(
            return_value=SimpleNamespace(
                scope_mode="all",
                visible_org_ids=[],
                manageable_org_ids=[],
                scope_root_ids=[],
                effective_scope_org_ids=[],
                primary_org_id=None,
                custom_org_ids=[],
            )
        ),
    )

    operation = InternalOperation(
        operation_id=f"GET:{_READ_PATH}",
        method="GET",
        path=_READ_PATH,
        scope="tenant",
        module="fixture",
        action="read",
        permission_code=_READ_PERMISSION,
    )
    monkeypatch.setattr(
        internal_api_executor,
        "get_operation",
        lambda operation_id: (
            operation if operation_id == operation.operation_id else None
        ),
    )
    tool = next(
        t
        for t in build_internal_ops_tool_definitions()
        if t.name == TOOL_INVOKE_OPERATION
    )

    api = FastAPI()
    api.dependency_overrides[get_db] = request_db
    api.add_middleware(permission.PermissionMiddleware)

    @api.get(_READ_PATH)
    async def read_record(request: Request, admin: ActiveTenantAdmin):
        if _READ_PERMISSION not in request.state.user_permissions:
            raise HTTPException(403)
        return {"record": 42, "tenant_id": admin.tenant_id, "admin_id": admin.id}

    @api.get("/fixture/stream")
    async def stream(
        request: Request,
        admin: ActiveTenantAdmin,
        db: DbSession,
        lifecycle_changed: bool = False,
    ):
        # Capture the authenticated session while the stream is being prepared.
        proxy = InternalApiExecutor()
        context = ExecutionContext(
            tenant_id=admin.tenant_id,
            agent_id=11,
            user_id=admin.id,
            user_role=TOKEN_SCOPE_TENANT_ADMIN,
            permissions=request.state.user_permissions,
            conversation_id=13,
            db=db,
        )

        async def emit():
            if lifecycle_changed:
                with Session(engine) as session:
                    employee = session.get(TenantAdmin, context.user_id)
                    employee.is_active = False
                    employee.session_revocation_epoch += 1
                    session.commit()
                    employee.is_active = True
                    session.commit()
            # A later tool task consumes the captured identity even without ambient request context.
            result = await Context().run(
                asyncio.create_task,
                proxy.execute(
                    tool,
                    "fixture-call",
                    {"operation_id": operation.operation_id},
                    context,
                ),
            )
            yield result.output or json.dumps({"error": result.error})

        return StreamingResponse(emit(), media_type="application/json")

    proxy_claims = []

    async def transport_app(scope, receive, send):
        scope.setdefault("state", {})["tenant_ctx"] = TenantContext(
            tenant_id=7, tenant=SimpleNamespace(id=7)
        )
        if scope["path"] == _READ_PATH:
            token = Headers(scope=scope)["authorization"].removeprefix("Bearer ")
            proxy_claims.append(_decode_token_no_blacklist(token))
        await api(scope, receive, send)

    real_client = httpx.AsyncClient

    def local_client(**kwargs):
        return real_client(
            **{**kwargs, "base_url": _FIXTURE_API},
            transport=httpx.ASGITransport(app=transport_app),
        )

    monkeypatch.setattr(internal_api_executor.httpx, "AsyncClient", local_client)
    try:
        yield engine, local_client, proxy_claims
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("employee_epoch", "legacy", "lifecycle_changed"),
    [
        pytest.param(0, True, False, id="legacy-zero"),
        pytest.param(4, False, False, id="current-session"),
        pytest.param(4, False, True, id="employee-lifecycle-change"),
    ],
)
async def test_tenant_admin_proxy_preserves_the_authenticated_session(
    tenant_proxy_fixture,
    employee_epoch,
    legacy,
    lifecycle_changed,
):
    engine, client_for_fixture, proxy_claims = tenant_proxy_fixture
    with Session(engine) as db:
        db.add(
            Tenant(
                id=7, name="Fixture tenant", code="fixture", session_revocation_epoch=5
            )
        )
        db.add(
            TenantAdmin(
                id=19,
                tenant_id=7,
                username="fixture",
                email="fixture@example.invalid",
                password_hash="fixture",
                session_revocation_epoch=employee_epoch,
            )
        )
        db.commit()

    session_claims = {"tenant_id": 7, TENANT_SESSION_EPOCH_CLAIM: 5}
    if not legacy:
        session_claims[TENANT_ADMIN_SESSION_EPOCH_CLAIM] = employee_epoch
    token, _ = create_access_token(
        19, TOKEN_SCOPE_TENANT_ADMIN, extra_claims=session_claims
    )

    async with client_for_fixture() as client:
        response = await client.get(
            "/fixture/stream",
            params={"lifecycle_changed": str(lifecycle_changed).lower()},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status_code"] == (401 if lifecycle_changed else 200)
    assert payload["ok"] is (not lifecycle_changed)
    if not lifecycle_changed:
        assert payload["body"] == {"record": 42, "tenant_id": 7, "admin_id": 19}
    (claims,) = proxy_claims
    assert claims["sub"] == "19"
    assert claims["scope"] == TOKEN_SCOPE_TENANT_ADMIN
    assert claims["tenant_id"] == 7
    assert claims[TENANT_SESSION_EPOCH_CLAIM] == 5
    assert claims[TENANT_ADMIN_SESSION_EPOCH_CLAIM] == employee_epoch
