"""WeCom CorpApp protocol and plugin-owned persistence.

Only the host login-provider adapter calls this module. It never issues sessions.
"""

from __future__ import annotations

import re
import secrets
from urllib.parse import urlencode

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_data, encrypt_data

_CORP_ID = re.compile(r"^ww[a-zA-Z0-9]{8,64}$")
_AGENT_ID = re.compile(r"^[0-9]{1,20}$")
_USER_ID = re.compile(r"^[^\s/]{1,128}$")
_GET_TOKEN = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
_GET_USER = "https://qyapi.weixin.qq.com/cgi-bin/auth/getuserinfo"
_QR_CONNECT = "https://login.work.weixin.qq.com/wwlogin/sso/login"


class WeComProviderError(ValueError):
    """Safe, non-sensitive provider error."""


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
            raise WeComProviderError("企业微信 CorpID 或 AgentID 格式无效")
        if secret is not None and not secret.strip():
            secret = None
        old = await cls.get_config(db, side, tenant_id)
        if (
            old
            and not secret
            and (corp_id != old["corp_id"] or agent_id != old["agent_id"])
        ):
            raise WeComProviderError("更换 CorpID 或 AgentID 时必须同时更新应用 Secret")
        cipher = (
            encrypt_data(secret)
            if secret
            else (old["secret_ciphertext"] if old else "")
        )
        if not cipher:
            raise WeComProviderError("应用 Secret 必填")
        revision = secrets.token_hex(24)
        if old:
            await db.execute(
                text(
                    "UPDATE px_wecom_admin_login_configs SET corp_id=:corp_id, agent_id=:agent_id, secret_ciphertext=:cipher, callback_host=:host, enabled=:enabled, revision=:revision WHERE id=:id"
                ),
                {
                    "corp_id": corp_id,
                    "agent_id": agent_id,
                    "cipher": cipher,
                    "host": callback_host,
                    "enabled": enabled,
                    "revision": revision,
                    "id": old["id"],
                },
            )
        else:
            await db.execute(
                text(
                    "INSERT INTO px_wecom_admin_login_configs (side, tenant_id, corp_id, agent_id, secret_ciphertext, callback_host, enabled, revision) VALUES (:side, :tenant_id, :corp_id, :agent_id, :cipher, :host, :enabled, :revision)"
                ),
                {
                    "side": side,
                    "tenant_id": tenant_id,
                    "corp_id": corp_id,
                    "agent_id": agent_id,
                    "cipher": cipher,
                    "host": callback_host,
                    "enabled": enabled,
                    "revision": revision,
                },
            )
        # A saved application identity invalidates previous explicit bindings.
        await db.execute(
            text(
                "DELETE FROM px_wecom_admin_login_bindings WHERE side=:side AND tenant_id IS NOT DISTINCT FROM :tenant_id"
            ),
            {"side": side, "tenant_id": tenant_id},
        )
        return {
            "corp_id": corp_id,
            "agent_id": agent_id,
            "callback_host": callback_host,
            "enabled": enabled,
            "secret_set": True,
        }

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
            raise WeComProviderError("企业微信授权失败")
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                token_resp = await client.get(
                    _GET_TOKEN,
                    params={
                        "corpid": config["corp_id"],
                        "corpsecret": decrypt_data(config["secret_ciphertext"]),
                    },
                )
                token_resp.raise_for_status()
                token_data = token_resp.json()
                if token_data.get("errcode") != 0 or not token_data.get("access_token"):
                    raise WeComProviderError("企业微信应用凭据验证失败")
                user_resp = await client.get(
                    _GET_USER,
                    params={"access_token": token_data["access_token"], "code": code},
                )
                user_resp.raise_for_status()
                user_data = user_resp.json()
        except WeComProviderError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise WeComProviderError("企业微信身份验证失败") from exc
        if user_data.get("errcode") != 0:
            raise WeComProviderError("企业微信身份验证失败")
        userid = user_data.get("UserId") or user_data.get("userid")
        if not isinstance(userid, str) or not _USER_ID.fullmatch(userid):
            # OpenId is an external contact, never an internal administrator.
            raise WeComProviderError("仅支持企业内部成员登录")
        return userid

    @classmethod
    async def test_connection(cls, config) -> bool:
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                response = await client.get(
                    _GET_TOKEN,
                    params={
                        "corpid": config["corp_id"],
                        "corpsecret": decrypt_data(config["secret_ciphertext"]),
                    },
                )
                response.raise_for_status()
                data = response.json()
                return data.get("errcode") == 0 and bool(data.get("access_token"))
        except (httpx.HTTPError, ValueError, KeyError):
            return False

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
