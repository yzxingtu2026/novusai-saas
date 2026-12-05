"""Employee session and management routes on disposable PostgreSQL and Redis."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request
from httpx import ASGITransport, AsyncClient
from socketio import AsyncNamespace
from socketio.exceptions import ConnectionRefusedError as SocketRefused

from app.api.admin.tenant_admins import router as tenant_admin_management
from app.configs.service import ConfigService
from app.core.security import (
    TENANT_ADMIN_SESSION_EPOCH_CLAIM,
    TENANT_SESSION_EPOCH_CLAIM,
    TOKEN_SCOPE_TENANT_ADMIN,
    create_access_token,
    create_impersonate_token,
    decode_token,
)
from app.login_provider.flows import regular_admin_claims
from app.middleware.tenant import TenantContext
from app.models import Tenant, TenantAdmin
from app.plugins.asset_runtime import authorize_plugin_asset_request
from app.plugins.sio_auth import PluginAuthNamespaceWrapper
from app.services.common.auth_domains.tenant_admin_auth import AuthTenantAdminDomain
from app.services.tenant.tenant_admin_service import TenantAdminService
from app.sio import tenant_revocation
from app.sio.socket_trace import tenant_socket_session_is_current
from app.sio.tenant_ns import TenantNamespace
from tests.integration.test_platform_tenant_epoch_postgresql import (
    _PASSWORD,
    _application,
    _seed_accounts,
)
from tests.integration.test_platform_tenant_epoch_postgresql import (
    epoch_fixture as epoch_fixture,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]
HOST = "epoch-api.fixture.invalid"


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _auth_application(factory, employee_id, monkeypatch):
    async def tenant_config(_service, _tenant, key, default=None):
        return False if key == "tenant_captcha_enabled" else default

    async def platform_config(_service, _key, default=None):
        return default

    monkeypatch.setattr(ConfigService, "get_tenant_config", tenant_config)
    monkeypatch.setattr(ConfigService, "get_platform_config", platform_config)
    app = _application(factory)
    app.include_router(tenant_admin_management, prefix="/api/admin")

    @app.middleware("http")
    async def fixture_context(request, call_next):
        if request.url.path.startswith("/api/admin/tenants/"):
            request.state.user_permissions = {"tenant_admin:update"}
        else:
            request.state.tenant_ctx = TenantContext(
                tenant_id=employee_id,
                tenant_code="epoch-test",
                tenant=SimpleNamespace(id=employee_id),
            )
        return await call_next(request)

    return app


async def _password_login(client):
    return await client.post(
        "/api/tenant/auth/login",
        json={"username": "TenantAdmin", "password": _PASSWORD},
    )


async def test_employee_reactivation_rejects_old_http_and_realtime_sessions(
    epoch_fixture, monkeypatch
):
    engine, factory, redis, identity_id, _disconnect = epoch_fixture
    await _seed_accounts(engine, factory, identity_id)
    monkeypatch.setattr(
        "app.plugins.asset_runtime.evaluate_plugin_runtime_gate",
        AsyncMock(return_value=SimpleNamespace(allowed=True)),
    )

    async def plugin_asset(token):
        request = Request(
            {
                "type": "http",
                "headers": [(b"authorization", f"Bearer {token}".encode())],
            }
        )
        async with factory() as db:
            return await authorize_plugin_asset_request(db, request, "fixture-plugin")

    monkeypatch.setattr(
        "app.sio.ws_config.get_ws_configs",
        AsyncMock(return_value={"ws_enabled": True, "ws_max_connections_per_user": 5}),
    )
    delegate = AsyncNamespace("/employee-fixture")
    delegate.on_connect = AsyncMock()
    namespaces = [
        TenantNamespace("/tenant"),
        PluginAuthNamespaceWrapper(
            delegate, "employee_fixture", auth_scopes=["tenant_admin"]
        ),
    ]
    for namespace in namespaces:
        namespace.get_session = AsyncMock(return_value=None)
        namespace.save_session = AsyncMock()
        namespace.enter_room = AsyncMock()
        namespace.emit = AsyncMock()

    scheduled = asyncio.Event()
    release = asyncio.Event()
    run_revocation = tenant_revocation._revoke_employee_after_commit

    async def delay_cleanup(tenant_id, admin_id, epoch):
        scheduled.set()
        await release.wait()
        await run_revocation(tenant_id, admin_id, epoch)

    monkeypatch.setattr(
        tenant_revocation, "_revoke_employee_after_commit", delay_cleanup
    )
    operator = create_access_token(identity_id, "admin")[0]
    legacy = create_access_token(
        identity_id,
        TOKEN_SCOPE_TENANT_ADMIN,
        extra_claims={"tenant_id": identity_id, TENANT_SESSION_EPOCH_CLAIM: 0},
    )[0]
    legacy_claims = await decode_token(legacy)
    old_socket = {
        "tenant_id": identity_id,
        "user_type": "tenant_admin",
        "user_id": identity_id,
        "token_jti": legacy_claims["jti"],
        "token_exp": legacy_claims["exp"],
        TENANT_SESSION_EPOCH_CLAIM: 0,
    }
    assert await tenant_socket_session_is_current(old_socket)
    assert (await plugin_asset(legacy)).allowed
    async with factory() as db:
        row = await TenantAdminService(db, identity_id).toggle_status(
            identity_id, False
        )
        assert row.session_revocation_epoch == 1
        await db.rollback()
    assert not scheduled.is_set()
    assert await tenant_socket_session_is_current(old_socket)

    route = f"/api/admin/tenants/{identity_id}/admins/{identity_id}/status"
    async with AsyncClient(
        transport=ASGITransport(
            app=_auth_application(factory, identity_id, monkeypatch)
        ),
        base_url=f"http://{HOST}",
    ) as client:
        login = await _password_login(client)
        assert login.status_code == 200
        prior = login.json()["data"]
        assert (
            await client.get("/probe/tenant", headers=_bearer(legacy))
        ).status_code == 200
        try:
            stopped = await client.put(
                route, headers=_bearer(operator), json={"is_active": False}
            )
            assert stopped.status_code == 200
            assert stopped.json()["data"] == {"id": identity_id, "is_active": False}
            await asyncio.wait_for(scheduled.wait(), timeout=2)
            assert (await _password_login(client)).status_code == 401
            resumed = await client.put(
                route, headers=_bearer(operator), json={"is_active": True}
            )
            assert resumed.status_code == 200
            assert resumed.json()["data"]["is_active"] is True

            assert await decode_token(prior["access_token"]) is not None
            assert (
                await client.get("/probe/tenant", headers=_bearer(legacy))
            ).status_code == 401
            assert (
                await client.post(
                    "/api/tenant/auth/refresh",
                    json={"refresh_token": prior["refresh_token"]},
                )
            ).status_code == 401
            assert not await tenant_socket_session_is_current(old_socket)
            asset = await plugin_asset(legacy)
            assert not asset.allowed and asset.reason_code == "invalid_token"
            for namespace in namespaces:
                with pytest.raises(SocketRefused):
                    await namespace.on_connect(
                        "old-employee", {"HTTP_HOST": HOST}, {"token": legacy}
                    )
                namespace.enter_room.assert_not_awaited()

            new_login = await _password_login(client)
            assert new_login.status_code == 200
            fresh = new_login.json()["data"]
            fresh_access = await decode_token(fresh["access_token"])
            assert fresh_access[TENANT_ADMIN_SESSION_EPOCH_CLAIM] == 1
            assert fresh_access[TENANT_SESSION_EPOCH_CLAIM] == 0
        finally:
            release.set()
            await asyncio.gather(*tuple(tenant_revocation._tasks))

        fresh_refresh = await decode_token(fresh["refresh_token"])
        assert (
            await redis.hget(
                f"active_tokens:tenant_admin:{identity_id}", fresh_access["jti"]
            )
            == fresh_refresh["jti"]
        )
        rotated = await client.post(
            "/api/tenant/auth/refresh", json={"refresh_token": fresh["refresh_token"]}
        )
        assert rotated.status_code == 200
        again = await client.post(
            "/api/tenant/auth/refresh",
            json={"refresh_token": rotated.json()["data"]["refresh_token"]},
        )
        assert again.status_code == 200
        access = again.json()["data"]["access_token"]
        assert (await plugin_asset(access)).allowed
        for namespace in namespaces:
            await namespace.on_connect(
                "fresh-employee", {"HTTP_HOST": HOST}, {"token": access}
            )
            try:
                session = namespace.save_session.await_args.args[1]
                assert session[TENANT_ADMIN_SESSION_EPOCH_CLAIM] == 1
            finally:
                await namespace.on_disconnect("fresh-employee")
        stopped_again = await client.put(
            route, headers=_bearer(operator), json={"is_active": False}
        )
        assert stopped_again.status_code == 200
        await asyncio.gather(*tuple(tenant_revocation._tasks))
        assert await decode_token(access) is None
        assert (
            await client.get("/probe/admin", headers=_bearer(operator))
        ).status_code == 200


async def test_impersonation_refresh_keeps_wecom_provenance(epoch_fixture, monkeypatch):
    engine, factory, _redis, identity_id, _disconnect = epoch_fixture
    await _seed_accounts(engine, factory, identity_id)
    async with factory.begin() as db:
        employee = await db.get(TenantAdmin, identity_id)
        employee.is_owner = True
        employee.session_revocation_epoch = 3
    async with AsyncClient(
        transport=ASGITransport(
            app=_auth_application(factory, identity_id, monkeypatch)
        ),
        base_url=f"http://{HOST}",
    ) as client:
        temporary = create_impersonate_token(
            admin_id=identity_id,
            target_scope=TOKEN_SCOPE_TENANT_ADMIN,
            target_tenant_id=identity_id,
            target_role_id=12,
        )
        exchanged = await client.post(
            "/api/tenant/auth/impersonate", json={"impersonate_token": temporary}
        )
        assert exchanged.status_code == 200
        refresh = exchanged.json()["data"]["refresh_token"]
        rotated = await client.post(
            "/api/tenant/auth/refresh", json={"refresh_token": refresh}
        )
        assert rotated.status_code == 200
        for name in ("access_token", "refresh_token"):
            claims = await decode_token(rotated.json()["data"][name])
            assert claims["impersonated_by"] == identity_id
            assert claims["impersonate_role_id"] == 12
            assert claims[TENANT_ADMIN_SESSION_EPOCH_CLAIM] == 3
        access = rotated.json()["data"]["access_token"]
        req = Request(
            {
                "type": "http",
                "headers": [(b"authorization", f"Bearer {access}".encode())],
            }
        )
        with pytest.raises(HTTPException) as rejected:
            await regular_admin_claims(req, "tenant", identity_id)
        assert rejected.value.status_code == 401

    async with factory() as db:
        account = await db.get(Tenant, identity_id)
        assert account.session_revocation_epoch == 0


async def test_password_login_started_before_stop_cannot_issue_after_resume(
    epoch_fixture, monkeypatch
):
    engine, factory, _redis, identity_id, _disconnect = epoch_fixture
    await _seed_accounts(engine, factory, identity_id)
    credentials_checked = asyncio.Event()
    continue_login = asyncio.Event()
    issue = AuthTenantAdminDomain.issue_login_tokens

    async def before_issue(self, account, **kwargs):
        assert kwargs["password_confirmation"][1] == 0
        credentials_checked.set()
        await continue_login.wait()
        return await issue(self, account, **kwargs)

    monkeypatch.setattr(AuthTenantAdminDomain, "issue_login_tokens", before_issue)
    async with AsyncClient(
        transport=ASGITransport(
            app=_auth_application(factory, identity_id, monkeypatch)
        ),
        base_url=f"http://{HOST}",
    ) as client:
        login = asyncio.create_task(_password_login(client))
        try:
            await asyncio.wait_for(credentials_checked.wait(), timeout=3)
            async with factory.begin() as db:
                stopped = await TenantAdminService(db, identity_id).toggle_status(
                    identity_id, False
                )
                assert stopped.session_revocation_epoch == 1
            async with factory.begin() as db:
                resumed = await TenantAdminService(db, identity_id).toggle_status(
                    identity_id, True
                )
                assert resumed.is_active and resumed.session_revocation_epoch == 1
        finally:
            continue_login.set()
            rejected = await login
            await asyncio.gather(*tuple(tenant_revocation._tasks))
        assert rejected.status_code == 401
        assert "access_token" not in rejected.json()
        monkeypatch.setattr(AuthTenantAdminDomain, "issue_login_tokens", issue)
        assert (await _password_login(client)).status_code == 200
