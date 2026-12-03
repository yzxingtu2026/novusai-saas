"""Provider protocol checks without a database or real WeCom credentials."""

import httpx
import pytest

from app.plugins.module_loader import load_plugin_handler


def _provider():
    cls = load_plugin_handler("wecom-admin-login", "provider.WeComLoginProvider")
    assert cls is not None
    return cls


def test_authorize_url_uses_official_https_endpoint():
    url = _provider().authorize_url(
        {"corp_id": "ww1234567890", "agent_id": "123"},
        "opaque-state",
        "https://tenant.example.com/api/public/login-provider/tenant/callback",
    )
    parsed = httpx.URL(url)
    assert parsed.scheme == "https"
    assert parsed.host == "login.work.weixin.qq.com"
    assert parsed.path == "/wwlogin/sso/login"
    assert parsed.params["login_type"] == "CorpApp"
    assert parsed.params["appid"] == "ww1234567890"
    assert parsed.params["state"] == "opaque-state"
    assert parsed.params["redirect_uri"].startswith("https://tenant.example.com/")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_payload", "expected"),
    [
        ({"errcode": 0, "UserId": "internal-user"}, "internal-user"),
        ({"errcode": 0, "OpenId": "external-user"}, None),
        ({"errcode": 40029, "UserId": "internal-user"}, None),
        ({"errcode": 0, "UserId": ""}, None),
    ],
)
async def test_only_successful_internal_member_is_accepted(
    monkeypatch, user_payload, expected
):
    provider = _provider()
    module = __import__(provider.__module__, fromlist=["httpx"])
    real_client = httpx.AsyncClient

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/gettoken":
            return httpx.Response(
                200, json={"errcode": 0, "access_token": "upstream-token"}
            )
        assert request.url.path == "/cgi-bin/auth/getuserinfo"
        return httpx.Response(200, json=user_payload)

    transport = httpx.MockTransport(responder)
    monkeypatch.setattr(
        module.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )
    config = {
        "corp_id": "ww1234567890",
        "secret_ciphertext": "ignored-by-mock",
    }
    monkeypatch.setattr(module, "decrypt_data", lambda _: "secret")
    if expected:
        assert await provider.fetch_userid(config, "wecom-code") == expected
    else:
        with pytest.raises(ValueError):
            await provider.fetch_userid(config, "wecom-code")
