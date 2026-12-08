"""Behavioral checks for the tenant WeCom impersonation read boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import login_provider_management as management
from app.login_provider import flows


def _request():
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "path": "/tenant/login-provider/config",
            "headers": [(b"authorization", b"Bearer fixture")],
        }
    )


@pytest.mark.asyncio
async def test_impersonation_session_is_accepted_only_for_explicit_read(monkeypatch):
    monkeypatch.setattr(
        flows,
        "get_token_payload_with_scope",
        AsyncMock(
            return_value={
                "sub": "7",
                "jti": "session",
                "impersonated_by": 9,
                "impersonate_role_id": 12,
            }
        ),
    )
    claims = await flows.regular_admin_claims(
        _request(), "tenant", 7, allow_impersonation=True
    )
    assert claims["impersonate_role_id"] == 12
    with pytest.raises(HTTPException) as exc:
        await flows.regular_admin_claims(_request(), "tenant", 7)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_projected_role_view_is_read_only_and_secret_is_redacted(monkeypatch):
    permissions = [
        SimpleNamespace(
            code="plugin.wecom-admin-login.wecom_login_config_tenant:view",
            is_enabled=True,
            is_deleted=False,
        )
    ]
    role = SimpleNamespace(permissions=permissions, is_active=True)
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalar_one_or_none=lambda: role,
            )
        )
    )
    monkeypatch.setattr(
        management.PermissionService,
        "_get_tenant_plan_permissions",
        AsyncMock(
            return_value=(
                {permissions[0].code},
                set(),
            ),
        ),
    )
    monkeypatch.setattr(
        management,
        "regular_admin_claims",
        AsyncMock(return_value={"impersonated_by": 9, "impersonate_role_id": 12}),
    )
    provider = SimpleNamespace(
        get_config=AsyncMock(
            return_value={
                "corp_id": "wwcorp",
                "agent_id": "123",
                "callback_host": "tenant.test",
                "enabled": True,
                "secret_ciphertext": "encrypted-secret",
            }
        )
    )
    monkeypatch.setattr(
        management,
        "require_login_provider",
        AsyncMock(
            return_value=SimpleNamespace(
                tenant_id=3, host="tenant.test", provider=provider
            )
        ),
    )
    monkeypatch.setattr(management, "_domains", AsyncMock(return_value=["tenant.test"]))
    monkeypatch.setattr(
        management,
        "list_domain_proofs",
        AsyncMock(return_value=[{"host": "tenant.test", "filename": "WW_verify.txt"}]),
    )

    result = await management._config_info(
        db, _request(), "tenant", SimpleNamespace(id=7, is_super=False)
    )
    assert result["can_configure"] is False
    assert result["read_only_reason"] == "platform_impersonation"
    assert result["config"] == {
        "corp_id": "wwcorp",
        "agent_id": "123",
        "callback_host": "tenant.test",
        "enabled": True,
        "secret_set": True,
    }
    assert result["domain_proofs"][0]["filename"] == "WW_verify.txt"


@pytest.mark.asyncio
async def test_projected_role_cannot_read_without_view_or_configure(monkeypatch):
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalar_one_or_none=lambda: SimpleNamespace(
                    permissions=[], is_active=True
                ),
            )
        )
    )
    monkeypatch.setattr(
        management.PermissionService,
        "_get_tenant_plan_permissions",
        AsyncMock(return_value=(set(), set())),
    )
    assert (
        await management.PermissionService(db).get_tenant_projected_role_permissions(
            3, 12
        )
        == set()
    )


@pytest.mark.asyncio
async def test_projected_role_query_is_bound_to_the_authenticated_tenant(monkeypatch):
    db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None))
    )
    plan = AsyncMock(
        return_value=(
            {"plugin.wecom-admin-login.wecom_login_config_tenant:view"},
            set(),
        )
    )
    monkeypatch.setattr(
        management.PermissionService, "_get_tenant_plan_permissions", plan
    )

    assert (
        await management.PermissionService(db).get_tenant_projected_role_permissions(
            3, 12
        )
        == set()
    )
    (query,) = db.execute.await_args.args
    assert query.compile().params == {"id_1": 12, "tenant_id_1": 3}
    assert "is_deleted IS false" in str(query)
    plan.assert_not_awaited()
