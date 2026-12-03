"""WeCom provider contracts exercised with an isolated HTTPX transport."""

from __future__ import annotations

import logging
from importlib import import_module
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.i18n import get_locale, set_locale
from app.login_provider.wecom_provider import WeComLoginProvider

TOKEN_PATH = "/cgi-bin/gettoken"
MEMBER_PATH = "/cgi-bin/auth/getuserinfo"
AGENT_PATH = "/cgi-bin/agent/get"
CONFIG = {
    "id": 9,
    "corp_id": "ww1234567890",
    "agent_id": "1000009",
    "revision": "fixture-revision-alpha",
    "secret_ciphertext": "sealed:fixture-application-secret",
}
FIXTURE_CODE = "fixture-authorization-code"


@pytest.fixture
def upstream(monkeypatch):
    provider = WeComLoginProvider
    module = import_module(provider.__module__)
    real_client = httpx.AsyncClient
    encrypted_cache = {}
    cache_ttls = {}

    def decrypt(ciphertext):
        return ciphertext.removeprefix("sealed:")

    async def read_cache(key):
        return encrypted_cache.get(key)

    async def write_cache(key, value, ttl):
        encrypted_cache[key] = value
        cache_ttls[key] = ttl

    def setup(responder):
        def client(**kwargs):
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False
            return real_client(transport=httpx.MockTransport(responder), **kwargs)

        monkeypatch.setattr(module.httpx, "AsyncClient", client)
        monkeypatch.setattr(module, "decrypt_data", decrypt)
        monkeypatch.setattr(module, "encrypt_data", lambda value: "sealed:" + value)
        monkeypatch.setattr(module, "cache_get", read_cache)
        monkeypatch.setattr(module, "cache_set", write_cache)
        return provider, module, encrypted_cache, cache_ttls

    return setup


def token_success(token="fixture-token", expires=7200):
    return httpx.Response(
        200, json={"errcode": 0, "access_token": token, "expires_in": expires}
    )


def test_authorize_url_uses_official_https_endpoint():
    callback = "https://tenant.example.com/api/public/login-provider/tenant/callback"
    url = httpx.URL(WeComLoginProvider.authorize_url(CONFIG, "state-opaque", callback))
    assert url.scheme == "https"
    assert url.host == "login.work.weixin.qq.com"
    assert url.path == "/wwlogin/sso/login"
    assert dict(url.params) == {
        "login_type": "CorpApp",
        "appid": CONFIG["corp_id"],
        "agentid": CONFIG["agent_id"],
        "redirect_uri": callback,
        "state": "state-opaque",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected", "error_key"),
    [
        ({"errcode": 0, "userid": "InternalUser"}, "InternalUser", None),
        (
            {"errcode": 0, "openid": "external-user"},
            None,
            "provider_internal_member_only",
        ),
        ({"errcode": 0, "userid": " "}, None, "provider_internal_member_only"),
        (
            {"errcode": 0, "userid": "other-corp/member"},
            None,
            "provider_internal_member_only",
        ),
        ({"errcode": 40029, "userid": "must-not-pass"}, None, "provider_bad_code"),
        ({"errcode": 50001}, None, "provider_bad_domain"),
        ({"errcode": 60020}, None, "provider_bad_ip"),
        ([], None, "provider_unavailable"),
        (
            {"errcode": False, "userid": "not-an-integer-error-code"},
            None,
            "provider_unavailable",
        ),
    ],
)
async def test_member_exchange_uses_only_successful_internal_identity(
    upstream, payload, expected, error_key
):
    def responder(request):
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "qyapi.weixin.qq.com"
        if request.url.path == TOKEN_PATH:
            assert request.url.params["corpid"] == CONFIG["corp_id"]
            assert request.url.params["corpsecret"] == "fixture-application-secret"
            return token_success()
        assert request.url.path == MEMBER_PATH
        assert request.url.params["access_token"] == "fixture-token"
        assert request.url.params["code"] == FIXTURE_CODE
        return httpx.Response(200, json=payload)

    provider, module, *_ = upstream(responder)
    if expected:
        assert await provider.fetch_userid(CONFIG, FIXTURE_CODE) == expected
    else:
        with pytest.raises(module.WeComProviderError) as rejected:
            await provider.fetch_userid(CONFIG, FIXTURE_CODE)
        assert rejected.value.key == f"wecom_login.{error_key}"


@pytest.mark.asyncio
async def test_token_tracking_separates_app_revision_and_tests_credentials_fresh(
    upstream,
):
    token_fetches = []
    exchanges = []
    apps = []

    def responder(request):
        if request.url.path == TOKEN_PATH:
            token = f"fixture-token-{len(token_fetches)}"
            token_fetches.append(token)
            return token_success(token)
        if request.url.path == AGENT_PATH:
            apps.append(dict(request.url.params))
            return httpx.Response(
                200, json={"errcode": 0, "agentid": 1000009, "close": 0}
            )
        assert request.url.path == MEMBER_PATH
        exchanges.append(request.url.params["access_token"])
        return httpx.Response(200, json={"errcode": 0, "userid": "InternalUser"})

    provider, module, encrypted, ttl = upstream(responder)
    assert await provider.fetch_userid(CONFIG, FIXTURE_CODE) == "InternalUser"
    assert await provider.fetch_userid(CONFIG, FIXTURE_CODE) == "InternalUser"
    changed = {**CONFIG, "revision": "fixture-revision-beta"}
    assert await provider.fetch_userid(changed, FIXTURE_CODE) == "InternalUser"
    other_app = {**CONFIG, "agent_id": "1000010"}
    assert await provider.fetch_userid(other_app, FIXTURE_CODE) == "InternalUser"
    assert await provider.test_connection(CONFIG) is True
    assert await provider.fetch_userid(CONFIG, FIXTURE_CODE) == "InternalUser"
    assert len(token_fetches) == 4
    assert apps == [{"access_token": token_fetches[3], "agentid": CONFIG["agent_id"]}]
    assert exchanges == [token_fetches[i] for i in (0, 0, 1, 2, 0)]
    assert encrypted[module._token_cache_key(CONFIG)] == "sealed:" + token_fetches[0]
    assert set(ttl.values()) == {7140}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent_reply",
    [
        {"errcode": 0, "agentid": 1000020, "close": 0},
        {"errcode": 0, "agentid": 1000009, "close": 1},
        {"errcode": 0, "close": 0},
        {"errcode": 60011, "errmsg": "upstream-private-details"},
    ],
)
async def test_application_probe_rejects_wrong_closed_or_inaccessible_agent(
    upstream, monkeypatch, caplog, agent_reply
):
    calls = []

    def responder(request):
        calls.append(request.url.path)
        assert request.url.host == "qyapi.weixin.qq.com"
        if request.url.path == TOKEN_PATH:
            return token_success()
        assert request.url.path == AGENT_PATH
        assert request.url.params["agentid"] == CONFIG["agent_id"]
        assert request.url.params["access_token"] == "fixture-token"
        return httpx.Response(200, json=agent_reply)

    provider, module, *_ = upstream(responder)
    monkeypatch.setattr(logging.getLogger("httpx"), "handlers", [caplog.handler])
    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        pytest.raises(module.WeComProviderError) as rejected,
    ):
        await provider.test_connection(CONFIG)
    assert calls == [TOKEN_PATH, AGENT_PATH]
    assert rejected.value.reason == "provider_application_unavailable"
    assert AGENT_PATH in caplog.text and "fixture-token" not in caplog.text
    assert "upstream-private-details" not in str(rejected.value)


@pytest.mark.asyncio
async def test_rejected_cached_token_refreshes_once(upstream):
    paths = []

    def responder(request):
        path = request.url.path
        paths.append(path)
        if path == TOKEN_PATH:
            return token_success("fixture-token-reissued", expires=50)
        if request.url.params["access_token"] == "fixture-obsolete-token":
            return httpx.Response(200, json={"errcode": 42001})
        assert request.url.params["access_token"] == "fixture-token-reissued"
        return httpx.Response(200, json={"errcode": 0, "userid": "InternalUser"})

    provider, module, encrypted, ttl = upstream(responder)
    key = module._token_cache_key(CONFIG)
    encrypted[key] = "sealed:fixture-obsolete-token"
    assert await provider.fetch_userid(CONFIG, FIXTURE_CODE) == "InternalUser"
    assert paths == [MEMBER_PATH, TOKEN_PATH, MEMBER_PATH]
    assert encrypted[key] == "sealed:fixture-token-reissued"
    assert ttl[key] == 45


@pytest.mark.asyncio
async def test_provider_rejects_malformed_token_response_with_safe_guidance(upstream):
    def responder(request):
        assert request.url.path == TOKEN_PATH
        return httpx.Response(200, json=[{"access_token": "must-not-accept"}])

    provider, module, *_ = upstream(responder)
    with pytest.raises(module.WeComProviderError) as rejected:
        await provider.test_connection(CONFIG)
    assert rejected.value.key == "wecom_login.provider_unavailable"


@pytest.mark.asyncio
async def test_httpx_logs_and_status_error_hide_full_wecom_query(
    upstream, caplog, monkeypatch
):
    paths = []

    def responder(request):
        paths.append(request.url.path)
        if request.url.path == TOKEN_PATH:
            return token_success()
        return httpx.Response(302, headers={"Location": "https://redirect.invalid/"})

    provider, module, *_ = upstream(responder)
    logger = logging.getLogger("httpx")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        pytest.raises(module.WeComProviderError) as rejected,
    ):
        await provider.fetch_userid(CONFIG, FIXTURE_CODE)
    assert paths == [TOKEN_PATH, MEMBER_PATH]
    assert rejected.value.__cause__ is None
    assert rejected.value.__suppress_context__ is True
    assert TOKEN_PATH in caplog.text
    assert MEMBER_PATH in caplog.text
    for secret in ("fixture-application-secret", FIXTURE_CODE, "fixture-token"):
        assert secret not in caplog.text
        assert secret not in str(rejected.value)


@pytest.mark.asyncio
async def test_provider_rejection_is_localized_without_upstream_message(upstream):
    def responder(request):
        assert request.url.path == TOKEN_PATH
        return httpx.Response(
            200, json={"errcode": 60020, "errmsg": "sensitive details"}
        )

    provider, module, *_ = upstream(responder)
    previous = get_locale()
    try:
        set_locale("zh_CN")
        with pytest.raises(module.WeComProviderError, match="企业可信 IP"):
            await provider.test_connection(CONFIG)
        set_locale("en")
        with pytest.raises(module.WeComProviderError, match="trusted IP") as rejected:
            await provider.test_connection(CONFIG)
        assert "sensitive details" not in str(rejected.value)
    finally:
        set_locale(previous)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "binding_sql", "probed"),
    [
        ({}, None, False),
        ({"secret": "fixture-application-secret"}, None, False),
        ({"enabled": False}, "UPDATE", False),
        ({"callback_host": "another.example.invalid"}, "UPDATE", False),
        ({"secret": "replacement-secret"}, "DELETE", True),
        ({"agent_id": "1000099", "secret": "replacement-secret"}, "DELETE", True),
    ],
)
async def test_existing_config_preserves_bindings_except_credentials_change(
    upstream, monkeypatch, overrides, binding_sql, probed
):
    provider, _, *_ = upstream(None)
    old = {**CONFIG, "callback_host": "example.invalid", "enabled": True}
    db = AsyncMock()
    monkeypatch.setattr(provider, "get_config", AsyncMock(return_value=old))
    monkeypatch.setattr(provider, "lock_config", AsyncMock(return_value=old))
    probe = AsyncMock(return_value=True)
    monkeypatch.setattr(provider, "test_connection", probe)
    values = {
        "corp_id": CONFIG["corp_id"],
        "agent_id": CONFIG["agent_id"],
        "secret": None,
        "callback_host": old["callback_host"],
        "enabled": True,
        **overrides,
    }
    await provider.save_config(db, "tenant", 5, **values)
    assert probe.await_count == int(probed)
    if binding_sql is None:
        db.execute.assert_not_awaited()
        return
    config_call, binding_call = db.execute.await_args_list
    updated_revision = config_call.args[1]["revision"]
    assert updated_revision != old["revision"]
    sql, params = binding_call.args
    assert str(sql).startswith(binding_sql)
    assert params["side"] == "tenant" and params["tenant_id"] == 5
    if binding_sql == "UPDATE":
        assert params["revision"] == updated_revision
        assert params["prior"] == old["revision"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identity_change",
    [{"corp_id": "ww9876543210"}, {"agent_id": "1000099"}],
)
async def test_identity_change_requires_new_secret(
    upstream, monkeypatch, identity_change
):
    provider, module, *_ = upstream(None)
    old = {**CONFIG, "secret_ciphertext": "sealed:fixture-application-secret"}
    db = AsyncMock()
    monkeypatch.setattr(provider, "get_config", AsyncMock(return_value=old))

    with pytest.raises(module.WeComProviderError) as rejected:
        await provider.save_config(
            db,
            "tenant",
            5,
            corp_id=identity_change.get("corp_id", CONFIG["corp_id"]),
            agent_id=identity_change.get("agent_id", CONFIG["agent_id"]),
            secret=None,
            callback_host="example.invalid",
            enabled=False,
        )

    assert rejected.value.key == "wecom_login.provider_secret_for_new_identity"
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_prospective_probe_never_writes_or_acquires_config_lock(
    upstream, monkeypatch
):
    provider, module, *_ = upstream(None)
    db = AsyncMock()
    lock = AsyncMock()
    probe = AsyncMock(
        side_effect=module.WeComProviderError("wecom_login.provider_bad_ip")
    )
    monkeypatch.setattr(
        provider,
        "get_config",
        AsyncMock(
            return_value={**CONFIG, "callback_host": "host.example", "enabled": False}
        ),
    )
    monkeypatch.setattr(provider, "lock_config", lock)
    monkeypatch.setattr(provider, "test_connection", probe)
    with pytest.raises(module.WeComProviderError) as failed:
        await provider.save_config(
            db,
            "admin",
            None,
            corp_id=CONFIG["corp_id"],
            agent_id=CONFIG["agent_id"],
            secret=None,
            callback_host="host.example",
            enabled=True,
        )
    assert failed.value.reason == "provider_bad_ip"
    probe.assert_awaited_once_with(
        {
            "corp_id": CONFIG["corp_id"],
            "agent_id": CONFIG["agent_id"],
            "secret_ciphertext": CONFIG["secret_ciphertext"],
        }
    )
    lock.assert_not_awaited()
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_config_changed_during_verified_enable_requires_reviewing_new_value(
    upstream, monkeypatch
):
    provider, module, *_ = upstream(None)
    db = AsyncMock()
    old = {**CONFIG, "callback_host": "host.example", "enabled": False}
    monkeypatch.setattr(provider, "get_config", AsyncMock(return_value=old))
    monkeypatch.setattr(
        provider,
        "lock_config",
        AsyncMock(return_value={**old, "revision": "changed-by-other-admin"}),
    )
    monkeypatch.setattr(provider, "test_connection", AsyncMock(return_value=True))
    with pytest.raises(module.WeComProviderError) as failed:
        await provider.save_config(
            db,
            "admin",
            None,
            corp_id=CONFIG["corp_id"],
            agent_id=CONFIG["agent_id"],
            secret=None,
            callback_host="host.example",
            enabled=True,
        )
    assert failed.value.reason == "provider_config_conflict"
    db.execute.assert_not_awaited()
