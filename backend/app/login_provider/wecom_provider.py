"""WeCom CorpApp protocol and plugin-owned persistence.

Only the host login-provider adapter calls this module. It never issues sessions.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken
from httpx import URL
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import _
from app.core.redis import cache_get, cache_set
from app.core.security import decrypt_data, encrypt_data

_CORP_ID = re.compile(r"^ww[a-zA-Z0-9]{8,64}$")
_AGENT_ID = re.compile(r"^[0-9]{1,20}$")
_USER_ID = re.compile(r"^[^\s/]{1,128}$")
_GET_TOKEN = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
_GET_USER = "https://qyapi.weixin.qq.com/cgi-bin/auth/getuserinfo"
_GET_AGENT = "https://qyapi.weixin.qq.com/cgi-bin/agent/get"
_QR_CONNECT = "https://login.work.weixin.qq.com/wwlogin/sso/login"
_API_PATHS = frozenset(
    {"/cgi-bin/gettoken", "/cgi-bin/auth/getuserinfo", "/cgi-bin/agent/get"}
)
_TOKEN_REJECTED = frozenset({40014, 42001})
_PROVIDER_ERRORS = {
    40029: "wecom_login.provider_bad_code",
    42003: "wecom_login.provider_bad_code",
    50001: "wecom_login.provider_bad_domain",
    60020: "wecom_login.provider_bad_ip",
}


class _WeComHttpLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple):
            return True
        # HTTPX INFO formats the URL argument with its query string.
        record.args = tuple(
            arg.copy_with(query=None)
            if isinstance(arg, URL)
            and arg.host == "qyapi.weixin.qq.com"
            and arg.path in _API_PATHS
            else arg
            for arg in args
        )
        return True


_httpx_logger = logging.getLogger("httpx")
_log_filter_name = "novusai_wecom_sensitive_query"
if not any(item.name == _log_filter_name for item in _httpx_logger.filters):
    _httpx_logger.addFilter(_WeComHttpLogFilter(_log_filter_name))


class WeComProviderError(ValueError):
    """Safe, non-sensitive provider error."""

    def __init__(self, key: str):
        self.key = key
        self.reason = key.removeprefix("wecom_login.")
        super().__init__(_(key))


def _same_secret(ciphertext: str, secret: str) -> bool:
    try:
        stored = decrypt_data(ciphertext).encode()
    except (InvalidToken, TypeError, ValueError):
        return False
    return secrets.compare_digest(stored, secret.encode())


async def _wecom_payload(client: httpx.AsyncClient, url: str, params: dict) -> dict:
    try:
        response = await client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise WeComProviderError("wecom_login.provider_unavailable") from None
    if not isinstance(payload, dict) or type(payload.get("errcode")) is not int:
        raise WeComProviderError("wecom_login.provider_unavailable")
    return payload


async def _fetch_token(client: httpx.AsyncClient, config) -> tuple[str, int]:
    try:
        secret = decrypt_data(config["secret_ciphertext"])
    except (InvalidToken, KeyError, TypeError, ValueError):
        raise WeComProviderError("wecom_login.provider_bad_credentials") from None
    data = await _wecom_payload(
        client, _GET_TOKEN, {"corpid": config["corp_id"], "corpsecret": secret}
    )
    code = data["errcode"]
    if code:
        raise WeComProviderError(
            _PROVIDER_ERRORS.get(code, "wecom_login.provider_bad_credentials")
        )
    token = data.get("access_token")
    expires = data.get("expires_in")
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 512
        or type(expires) is not int
        or expires <= 0
    ):
        raise WeComProviderError("wecom_login.provider_unavailable")
    lifetime = min(expires, 7200)
    return token, max(0, lifetime - min(60, max(1, lifetime // 10)))


def _token_cache_key(config) -> str:
    identity = "\0".join(
        str(config[name]) for name in ("id", "corp_id", "agent_id", "revision")
    )
    return f"login-provider:wecom:token:{hashlib.sha256(identity.encode()).hexdigest()}"


async def _cached_token(client, config, cache_key: str) -> tuple[str, bool]:
    encrypted = await cache_get(cache_key)
    if isinstance(encrypted, str) and encrypted:
        try:
            token = decrypt_data(encrypted)
        except (InvalidToken, TypeError, ValueError):
            token = ""
        if token:
            return token, True
    return await _renew_token(client, config, cache_key), False


async def _renew_token(client, config, cache_key: str) -> str:
    token, ttl = await _fetch_token(client, config)
    if ttl:
        await cache_set(cache_key, encrypt_data(token), ttl=ttl)
    return token


class WeComLoginProvider:
    """The host calls this provider only after its plugin runtime gate passes."""

    @staticmethod
    async def get_config(db: AsyncSession, side: str, tenant_id: int | None):
        result = await db.execute(
            text(
                "SELECT id, corp_id, agent_id, secret_ciphertext, callback_host, enabled, revision FROM px_wecom_admin_login_configs WHERE side = :side AND tenant_id IS NOT DISTINCT FROM :tenant_id"
            ),
            {"side": side, "tenant_id": tenant_id},
        )
        return result.mappings().one_or_none()

    @staticmethod
    async def lock_config(db: AsyncSession, side: str, tenant_id: int | None):
        result = await db.execute(
            text(
                "SELECT id, corp_id, agent_id, secret_ciphertext, callback_host, enabled, revision FROM px_wecom_admin_login_configs WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id FOR UPDATE"
            ),
            {"side": side, "tenant_id": tenant_id},
        )
        return result.mappings().one_or_none()

    @classmethod
    async def available_config(cls, db, side, tenant_id, host):
        row = await cls.get_config(db, side, tenant_id)
        if not row or not row["enabled"] or row["callback_host"] != host:
            return None
        if not row["corp_id"] or not row["agent_id"] or not row["secret_ciphertext"]:
            return None
        return row

    @classmethod
    async def save_config(
        cls,
        db: AsyncSession,
        side: str,
        tenant_id: int | None,
        *,
        corp_id: str,
        agent_id: str,
        secret: str | None,
        callback_host: str,
        enabled: bool,
    ) -> dict:
        if not _CORP_ID.fullmatch(corp_id) or not _AGENT_ID.fullmatch(agent_id):
            raise WeComProviderError("wecom_login.provider_bad_identity")
        if secret is not None and not secret.strip():
            secret = None
        old = await cls.get_config(db, side, tenant_id)
        app_changed = not old or (corp_id, agent_id) != (
            old["corp_id"],
            old["agent_id"],
        )
        if not secret and app_changed:
            key = (
                "wecom_login.provider_secret_for_new_identity"
                if old
                else "wecom_login.provider_secret_required"
            )
            raise WeComProviderError(key)
        old_cipher = old["secret_ciphertext"] if old else ""
        secret_changed = bool(
            secret and (not old_cipher or not _same_secret(old_cipher, secret))
        )
        if secret and (app_changed or secret_changed):
            cipher = encrypt_data(secret)
        else:
            cipher = old_cipher
        if not cipher:
            raise WeComProviderError("wecom_login.provider_secret_required")

        credentials_changed = app_changed or secret_changed
        changed = credentials_changed or (callback_host, enabled) != (
            old["callback_host"],
            old["enabled"],
        )
        if enabled and (credentials_changed or not old["enabled"]):
            # Probe prospective credentials without holding a row lock.
            await cls.test_connection(
                {"corp_id": corp_id, "agent_id": agent_id, "secret_ciphertext": cipher}
            )

        current = await cls.lock_config(db, side, tenant_id)
        before_revision = old["revision"] if old else None
        if (current["revision"] if current else None) != before_revision:
            raise WeComProviderError("wecom_login.provider_config_conflict")
        result = {
            "corp_id": corp_id,
            "agent_id": agent_id,
            "callback_host": callback_host,
            "enabled": enabled,
            "secret_set": True,
        }
        if not changed:
            return result

        revision = secrets.token_hex(24)
        values = {
            "side": side,
            "tenant_id": tenant_id,
            "corp_id": corp_id,
            "agent_id": agent_id,
            "cipher": cipher,
            "host": callback_host,
            "enabled": enabled,
            "revision": revision,
        }
        if current is None:
            inserted = await db.execute(
                text(
                    "INSERT INTO px_wecom_admin_login_configs "
                    "(side, tenant_id, corp_id, agent_id, secret_ciphertext, callback_host, enabled, revision) "
                    "VALUES (:side, :tenant_id, :corp_id, :agent_id, :cipher, :host, :enabled, :revision) "
                    "ON CONFLICT DO NOTHING RETURNING id"
                ),
                values,
            )
            if inserted.scalar_one_or_none() is None:
                raise WeComProviderError("wecom_login.provider_config_conflict")
            return result

        await db.execute(
            text(
                "UPDATE px_wecom_admin_login_configs SET corp_id=:corp_id, agent_id=:agent_id, "
                "secret_ciphertext=:cipher, callback_host=:host, enabled=:enabled, revision=:revision WHERE id=:id"
            ),
            {**values, "id": current["id"]},
        )
        if credentials_changed:
            await db.execute(
                text(
                    "DELETE FROM px_wecom_admin_login_bindings "
                    "WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id"
                ),
                {"side": side, "tenant_id": tenant_id},
            )
        else:
            # Renew flow state without invalidating bindings for the same application.
            await db.execute(
                text(
                    "UPDATE px_wecom_admin_login_bindings SET config_revision=:revision "
                    "WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id "
                    "AND config_revision=:prior"
                ),
                {
                    "side": side,
                    "tenant_id": tenant_id,
                    "revision": revision,
                    "prior": before_revision,
                },
            )
        return result

    @staticmethod
    def authorize_url(config, state: str, callback_url: str) -> str:
        query = urlencode(
            {
                "login_type": "CorpApp",
                "appid": config["corp_id"],
                "agentid": config["agent_id"],
                "redirect_uri": callback_url,
                "state": state,
            }
        )
        return f"{_QR_CONNECT}?{query}"

    @staticmethod
    async def fetch_userid(config, code: str) -> str:
        if not code or len(code.encode("utf-8")) > 512:
            raise WeComProviderError("wecom_login.provider_bad_code")
        cache_key = _token_cache_key(config)
        async with httpx.AsyncClient(
            timeout=8, follow_redirects=False, trust_env=False
        ) as client:
            token, cached = await _cached_token(client, config, cache_key)
            data = await _wecom_payload(
                client, _GET_USER, {"access_token": token, "code": code}
            )
            if cached and data["errcode"] in _TOKEN_REJECTED:
                token = await _renew_token(client, config, cache_key)
                data = await _wecom_payload(
                    client, _GET_USER, {"access_token": token, "code": code}
                )
        if data["errcode"]:
            raise WeComProviderError(
                _PROVIDER_ERRORS.get(
                    data["errcode"], "wecom_login.provider_unavailable"
                )
            )
        userid = data.get("userid")
        if not isinstance(userid, str) or not _USER_ID.fullmatch(userid):
            raise WeComProviderError("wecom_login.provider_internal_member_only")
        return userid

    @classmethod
    async def test_connection(cls, config) -> bool:
        agent_id = config.get("agent_id")
        if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
            raise WeComProviderError("wecom_login.provider_bad_identity")
        agent_number = int(agent_id)
        if agent_number <= 0:
            raise WeComProviderError("wecom_login.provider_bad_identity")

        async with httpx.AsyncClient(
            timeout=8, follow_redirects=False, trust_env=False
        ) as client:
            token, _ = await _fetch_token(client, config)
            app = await _wecom_payload(
                client, _GET_AGENT, {"access_token": token, "agentid": agent_id}
            )
        code = app["errcode"]
        if code:
            raise WeComProviderError(
                _PROVIDER_ERRORS.get(
                    code, "wecom_login.provider_application_unavailable"
                )
            )
        actual_agent = app.get("agentid")
        if (
            type(actual_agent) not in (int, str)
            or str(actual_agent) != str(agent_number)
            or app.get("close", 0) != 0
        ):
            raise WeComProviderError("wecom_login.provider_application_unavailable")
        return True

    @staticmethod
    async def binding(
        db: AsyncSession, side: str, tenant_id: int | None, admin_id: int
    ):
        result = await db.execute(
            text(
                "SELECT corp_id, userid, created_at FROM px_wecom_admin_login_bindings WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id AND admin_id=:admin_id"
            ),
            {"side": side, "tenant_id": tenant_id, "admin_id": admin_id},
        )
        return result.mappings().one_or_none()

    @staticmethod
    async def lookup(
        db: AsyncSession,
        side: str,
        tenant_id: int | None,
        corp_id: str,
        userid: str,
        config_revision: str,
    ):
        result = await db.execute(
            text(
                "SELECT admin_id FROM px_wecom_admin_login_bindings WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id AND corp_id=:corp_id AND userid=:userid AND config_revision=:revision"
            ),
            {
                "side": side,
                "tenant_id": tenant_id,
                "corp_id": corp_id,
                "userid": userid,
                "revision": config_revision,
            },
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def bind(
        db: AsyncSession,
        side: str,
        tenant_id: int | None,
        corp_id: str,
        userid: str,
        config_revision: str,
        admin_id: int,
    ):
        # Unique indexes on both member and administrator prevent concurrent duplicates.
        await db.execute(
            text(
                "DELETE FROM px_wecom_admin_login_bindings WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id AND admin_id=:admin_id"
            ),
            {"side": side, "tenant_id": tenant_id, "admin_id": admin_id},
        )
        await db.execute(
            text(
                "INSERT INTO px_wecom_admin_login_bindings (side, tenant_id, corp_id, userid, config_revision, admin_id) VALUES (:side, :tenant_id, :corp_id, :userid, :revision, :admin_id)"
            ),
            {
                "side": side,
                "tenant_id": tenant_id,
                "corp_id": corp_id,
                "userid": userid,
                "revision": config_revision,
                "admin_id": admin_id,
            },
        )

    @staticmethod
    async def unbind(db: AsyncSession, side: str, tenant_id: int | None, admin_id: int):
        await db.execute(
            text(
                "DELETE FROM px_wecom_admin_login_bindings WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id AND admin_id=:admin_id"
            ),
            {"side": side, "tenant_id": tenant_id, "admin_id": admin_id},
        )
