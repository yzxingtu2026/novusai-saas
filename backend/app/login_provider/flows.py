"""中文: 浏览器绑定的扫码及会话签发。 EN: Browser-bound QR flows and session issuance."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from urllib.parse import urlencode

from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.i18n import _
from app.core.rate_limit import check_login_rate_limit, get_request_client_ip
from app.core.redis import get_redis_client
from app.core.security import (
    TOKEN_SCOPE_ADMIN,
    TOKEN_SCOPE_TENANT_ADMIN,
    TOKEN_TYPE_ACCESS,
    get_token_payload_with_scope,
    tenant_admin_session_epoch_matches,
    tenant_session_epoch_matches,
)
from app.login_provider.runtime import require_login_provider
from app.models import Admin, Tenant, TenantAdmin
from app.services.common import AuthService

_STATE_TTL = 300
_TICKET_TTL = 90
_CREDENTIAL = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _stage_key(stage: str, credential: str) -> str:
    return f"login-provider:{stage}:{_digest(credential)}"


def _cookie(side: str, kind: str) -> str:
    return f"__Host-novus-wecom-{side}-{kind}"


def _credential(value: str | None) -> str | None:
    return value if isinstance(value, str) and _CREDENTIAL.fullmatch(value) else None


def _set_cookie(response: Response, side: str, kind: str, value: str, ttl: int) -> None:
    response.set_cookie(
        _cookie(side, kind),
        value,
        max_age=ttl,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_exchange_cookie(response: Response, side: str) -> None:
    _set_cookie(response, side, "ticket", "", 0)
    response.headers["cache-control"] = "no-store"


def _flow_error(status: int = 400) -> HTTPException:
    return HTTPException(status, _("wecom_login.flow_invalid"))


def _browser_digest(request: Request, side: str) -> str:
    browser = _credential(request.cookies.get(_cookie(side, "browser")))
    if browser is None:
        raise _flow_error()
    return _digest(browser)


async def _redis_read(stage: str, credential: str) -> tuple[str, dict] | None:
    try:
        raw = await get_redis_client().get(_stage_key(stage, credential))
    except (RedisError, RuntimeError):
        raise _flow_error(503) from None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return (raw, data) if isinstance(data, dict) else None


async def _redis_store(stage: str, data: dict, ttl: int) -> str:
    credential = secrets.token_urlsafe(32)
    try:
        created = await get_redis_client().set(
            _stage_key(stage, credential), json.dumps(data), nx=True, ex=ttl
        )
    except (RedisError, RuntimeError):
        raise _flow_error(503) from None
    if not created:
        raise _flow_error(503)
    return credential


async def _consume_exact(stage: str, credential: str, raw: str) -> None:
    # 中文: 随机键仅写一次，校验后由 Redis 原子取出并删除。
    # EN: Each random key is written once. Redis atomically reads and deletes after validation.
    try:
        consumed = await get_redis_client().getdel(_stage_key(stage, credential))
    except (RedisError, RuntimeError):
        raise _flow_error(503) from None
    if consumed != raw:
        raise _flow_error()


async def regular_admin_claims(
    request: Request, side: str, admin_id: int, *, allow_impersonation: bool = False
) -> dict:
    scheme, _separator, token = request.headers.get("authorization", "").partition(" ")
    scope = TOKEN_SCOPE_ADMIN if side == "admin" else TOKEN_SCOPE_TENANT_ADMIN
    claims = (
        await get_token_payload_with_scope(token, scope, TOKEN_TYPE_ACCESS)
        if scheme.lower() == "bearer"
        else None
    )
    if (
        not claims
        or str(claims.get("sub")) != str(admin_id)
        or ("impersonated_by" in claims and not allow_impersonation)
        or ("impersonate_role_id" in claims and "impersonated_by" not in claims)
        or not isinstance(claims.get("jti"), str)
        or not claims["jti"]
    ):
        raise HTTPException(401, _("wecom_login.session_changed"))
    return claims


async def _admin_account(
    db, side: str, tenant_id: int | None, admin_id: int, *, locked: bool
):
    model = Admin if side == "admin" else TenantAdmin
    query = select(model).where(
        model.id == admin_id, model.is_active.is_(True), model.is_deleted.is_(False)
    )
    if side == "tenant":
        query = query.where(TenantAdmin.tenant_id == tenant_id)
    if locked:
        query = query.with_for_update()
    account = await db.scalar(query.execution_options(populate_existing=True))
    scope = "admin" if side == "admin" else "tenant_admin"
    if account is None or await AuthService(db)._is_account_locked(admin_id, scope):
        raise HTTPException(403, _("wecom_login.account_unavailable"))
    return account


async def _binding_session(
    db, request, side, tenant_id, admin_id, *, locked: bool
) -> str:
    claims = await regular_admin_claims(request, side, admin_id)
    if side == "tenant":
        epoch = await db.scalar(
            select(Tenant.session_revocation_epoch).where(
                Tenant.id == tenant_id,
                Tenant.is_active.is_(True),
                Tenant.is_deleted.is_(False),
            )
        )
        if epoch is None or not tenant_session_epoch_matches(claims, epoch):
            raise HTTPException(401, _("wecom_login.session_changed"))
    account = await _admin_account(db, side, tenant_id, admin_id, locked=locked)
    if side == "tenant" and not tenant_admin_session_epoch_matches(
        claims, account.session_revocation_epoch
    ):
        raise HTTPException(401, _("wecom_login.session_changed"))
    return _digest(claims["jti"])


def _scope(bundle, browser: str) -> dict:
    return {
        "side": bundle.side,
        "tenant_id": bundle.tenant_id,
        "host": bundle.host,
        "browser": browser,
    }


def _config_identity(bundle, config) -> dict:
    return {
        "plugin": bundle.plugin_name,
        "grant": bundle.grant_stamp,
        "revision": config["revision"],
    }


def _matches(data: dict, expected: dict) -> bool:
    return all(data.get(key) == value for key, value in expected.items())


async def start_flow(
    db,
    request: Request,
    response: Response,
    side: str,
    *,
    action: str = "login",
    admin_id: int | None = None,
    already_limited: bool = False,
):
    if not already_limited:
        limited = await check_login_rate_limit(request)
        if limited:
            return limited
    if action not in {"login", "bind"} or (action == "bind") != (admin_id is not None):
        raise _flow_error()
    bundle = await require_login_provider(db, request, side)
    config = await bundle.provider.available_config(
        db, side, bundle.tenant_id, bundle.host
    )
    if config is None:
        raise HTTPException(404, _("wecom_login.unavailable"))
    session = (
        await _binding_session(
            db, request, side, bundle.tenant_id, admin_id, locked=False
        )
        if admin_id is not None
        else None
    )
    browser = _credential(
        request.cookies.get(_cookie(side, "browser"))
    ) or secrets.token_urlsafe(32)
    data = (
        _scope(bundle, _digest(browser))
        | _config_identity(bundle, config)
        | {
            "action": action,
            "admin_id": admin_id,
            "session": session,
        }
    )
    state = await _redis_store("state", data, _STATE_TTL)
    _set_cookie(response, side, "browser", browser, _STATE_TTL + _TICKET_TTL)
    response.headers["cache-control"] = "no-store"
    callback = f"https://{bundle.host}/api/public/login-provider/{side}/callback"
    return {"authorize_url": bundle.provider.authorize_url(config, state, callback)}


def _callback_redirect(
    side: str, flow: str, ticket: str | None = None
) -> RedirectResponse:
    markers = {
        "wecom_scope": side,
        "wecom_flow": flow,
        "wecom_result": "ok" if ticket else "error",
    }
    response = RedirectResponse(f"/?{urlencode(markers)}", status_code=303)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    if ticket:
        _set_cookie(response, side, "ticket", ticket, _TICKET_TTL)
    return response


async def finish_callback(db, request: Request, side: str):
    if side not in {"admin", "tenant"}:
        raise HTTPException(404, _("wecom_login.unavailable"))
    flow = "login"
    try:
        browser = _browser_digest(request, side)
        params = request.query_params
        state = (
            _credential(params.get("state"))
            if len(params.getlist("state")) == 1
            else None
        )
        record = await _redis_read("state", state) if state else None
        if record is None:
            raise _flow_error()
        raw, data = record
        if not _matches(data, {"side": side, "browser": browser}) or data.get(
            "action"
        ) not in {"login", "bind"}:
            raise _flow_error()
        flow = data["action"]
        bundle = await require_login_provider(db, request, side)
        config = await bundle.provider.available_config(
            db, side, bundle.tenant_id, bundle.host
        )
        if config is None or not _matches(
            data, _scope(bundle, browser) | _config_identity(bundle, config)
        ):
            raise _flow_error()
        await _consume_exact("state", state, raw)
        if len(params.getlist("code")) != 1 or not params.get("code"):
            raise _flow_error()
        userid = await bundle.provider.fetch_userid(config, params["code"])
        # 中文: 上游请求完成后复核插件授权和应用版本。
        # EN: Recheck plugin authorization and configuration after the provider call.
        await db.rollback()
        bundle = await require_login_provider(db, request, side)
        config = await bundle.provider.available_config(
            db, side, bundle.tenant_id, bundle.host
        )
        if config is None or not _matches(
            data, _scope(bundle, browser) | _config_identity(bundle, config)
        ):
            raise _flow_error()
        ticket = await _redis_store(
            "ticket",
            data | {"userid": userid, "corp_id": config["corp_id"]},
            _TICKET_TTL,
        )
    except (HTTPException, ValueError):
        return _callback_redirect(side, flow)
    return _callback_redirect(side, flow, ticket)


async def consume_ticket(
    db, request: Request, side: str, *, action: str, admin_id: int | None = None
):
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    ticket = _credential(request.cookies.get(_cookie(side, "ticket")))
    record = await _redis_read("ticket", ticket) if ticket else None
    if record is None:
        raise _flow_error()
    raw, data = record
    browser = _browser_digest(request, side)
    if not _matches(
        data, {"side": side, "browser": browser, "action": action, "admin_id": admin_id}
    ):
        raise _flow_error()

    # 中文: 授权、应用和管理员行锁持续到宿主事务提交。
    # EN: Hold the authorization, application and account locks until the host commits.
    bundle = await require_login_provider(db, request, side, locked=True)
    config = await bundle.provider.lock_config(db, side, bundle.tenant_id)
    if (
        config is None
        or not config["enabled"]
        or config["callback_host"] != bundle.host
        or not _matches(
            data,
            _scope(bundle, browser)
            | _config_identity(bundle, config)
            | {"corp_id": config["corp_id"]},
        )
    ):
        raise _flow_error()
    if admin_id is not None:
        current = await _binding_session(
            db, request, side, bundle.tenant_id, admin_id, locked=True
        )
        if current != data.get("session"):
            raise HTTPException(401, _("wecom_login.session_changed"))
    await _consume_exact("ticket", ticket, raw)
    if action == "bind":
        try:
            await bundle.provider.bind(
                db,
                side,
                bundle.tenant_id,
                config["corp_id"],
                data["userid"],
                config["revision"],
                admin_id,
            )
            await db.flush()
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != "23505":
                raise
            raise HTTPException(409, _("wecom_login.member_already_bound")) from None
        return {"bound": True}

    admin_id = await bundle.provider.lookup(
        db,
        side,
        bundle.tenant_id,
        config["corp_id"],
        data["userid"],
        config["revision"],
    )
    if admin_id is None:
        raise HTTPException(403, _("wecom_login.member_unbound"))
    admin = await _admin_account(db, side, bundle.tenant_id, admin_id, locked=True)
    auth = AuthService(db)
    client_ip = get_request_client_ip(request)
    if side == "admin":
        return await auth._issue_admin_login_tokens(
            admin, client_ip=client_ip, log_event="admin.login.wecom.success"
        )
    return await auth._issue_tenant_admin_login_tokens(
        admin, client_ip=client_ip, log_event="tenant_admin.login.wecom.success"
    )
