"""中文: 扫码回调及当前管理员身份约束。 EN: QR callback and current administrator constraints."""

from http.cookies import SimpleCookie
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException, Request, Response

from app.api import login_provider_management as management_service
from app.api.login_provider_management import ConfigUpdate, _verify_password
from app.core.i18n import _
from app.core.security import get_password_hash
from app.exceptions.base import AppException
from app.login_provider import flows
from app.login_provider.wecom_provider import WeComProviderError


@pytest.mark.parametrize("side,action", [("admin", "login"), ("tenant", "bind")])
def test_callback_has_same_origin_markers_and_host_only_ticket(side, action):
    ticket = "t" * 43
    response = flows._callback_redirect(side, action, ticket)
    target = urlsplit(response.headers["location"])
    assert response.status_code == 303
    assert (target.scheme, target.netloc, target.path, target.fragment) == (
        "",
        "",
        "/",
        "",
    )
    assert parse_qs(target.query) == {
        "wecom_scope": [side],
        "wecom_flow": [action],
        "wecom_result": ["ok"],
    }
    assert ticket not in response.headers["location"]
    cookies = SimpleCookie(response.headers["set-cookie"])
    cookie = cookies[f"__Host-novus-wecom-{side}-ticket"]
    assert cookie.value == ticket and all(cookie[k] for k in ("secure", "httponly"))
    assert (
        cookie["domain"],
        cookie["path"],
        cookie["samesite"],
        cookie["max-age"],
    ) == ("", "/", "lax", "90")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_callback_failure_marks_error_and_exchange_clears_its_cookie():
    error = flows._callback_redirect("tenant", "bind")
    assert parse_qs(urlsplit(error.headers["location"]).query)["wecom_result"] == [
        "error"
    ]
    assert "set-cookie" not in error.headers
    response = Response()
    flows.clear_exchange_cookie(response, "tenant")
    cookie = SimpleCookie(response.headers["set-cookie"])[
        "__Host-novus-wecom-tenant-ticket"
    ]
    assert cookie.value == "" and cookie["max-age"] == "0"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        None,
        {"sub": "2", "jti": "owned"},
        {"sub": "1", "jti": "owned", "impersonated_by": 6},
        {"sub": "1"},
    ],
)
async def test_binding_claims_reject_missing_different_and_impersonated_sessions(
    monkeypatch, claims
):
    async def verify(_token, _scope, _token_type):
        return claims

    monkeypatch.setattr(flows, "get_token_payload_with_scope", verify)
    request = Request(
        {"type": "http", "headers": [(b"authorization", b"Bearer fixture-token")]}
    )
    with pytest.raises(HTTPException) as error:
        await flows.regular_admin_claims(request, "tenant", 1)
    assert error.value.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_key", "reason"),
    [
        ("provider_bad_ip", "untrusted_ip"),
        ("provider_bad_domain", "invalid_callback_domain"),
        ("provider_bad_credentials", "invalid_credentials"),
        ("provider_application_unavailable", "invalid_application"),
        ("provider_secret_required", "secret_required"),
        ("provider_config_conflict", "config_conflict"),
        ("provider_unavailable", "connection_failed"),
    ],
)
async def test_config_failure_returns_same_actionable_reason_before_and_after_save(
    monkeypatch, provider_key, reason
):
    provider_error = WeComProviderError(f"wecom_login.{provider_key}")
    provider = SimpleNamespace(
        save_config=AsyncMock(side_effect=provider_error),
        get_config=AsyncMock(return_value={"present": True}),
        test_connection=AsyncMock(side_effect=provider_error),
    )
    bundle = SimpleNamespace(tenant_id=77, provider=provider)
    for dependency, result in (
        ("regular_admin_claims", None),
        ("require_login_provider", bundle),
        ("_require_config_permission", None),
        ("check_login_rate_limit", None),
        ("_domains", ["tenant.example.com"]),
    ):
        monkeypatch.setattr(
            management_service, dependency, AsyncMock(return_value=result)
        )

    db = AsyncMock()
    actor = SimpleNamespace(id=8)
    form = ConfigUpdate(
        corp_id="ww1234567890",
        agent_id="1000002",
        secret="fixture-secret-never-in-errors",
        callback_host="tenant.example.com",
        enabled=True,
    )
    with pytest.raises(AppException) as caught:
        await management_service._save_config(db, None, "tenant", actor, form)
    payload = caught.value.to_dict()
    assert caught.value.status_code == 400 and payload["code"] == 4000
    assert payload["data"] == {"reason": reason}
    assert form.secret not in repr(payload)
    db.commit.assert_not_awaited()

    assert await management_service._test_config(db, None, "tenant", actor) == {
        "credentials_valid": False,
        "callback_verified": False,
        "reason": reason,
    }


def test_bcrypt_input_rejection_returns_safe_invalid_credentials():
    admin = SimpleNamespace(
        password_hash=get_password_hash("fixture-ordinary-password")
    )
    for password in ("long-input-" * 7, "密" * 25):
        with pytest.raises(HTTPException) as caught:
            _verify_password(admin, password)
        assert caught.value.status_code == 403
        assert caught.value.detail == _("wecom_login.password_invalid")
        assert password not in str(caught.value)
    _verify_password(admin, "fixture-ordinary-password")
