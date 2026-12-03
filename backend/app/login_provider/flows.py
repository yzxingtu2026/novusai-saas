"""Short-lived browser-bound login flows and controlled host session issuance."""

from __future__ import annotations

import hashlib
import json
import secrets

from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.rate_limit import check_login_rate_limit, get_request_client_ip
from app.core.redis import get_redis_client
from app.core.security import (
    TOKEN_SCOPE_ADMIN,
    TOKEN_SCOPE_TENANT_ADMIN,
    TOKEN_TYPE_ACCESS,
    get_token_payload_with_scope,
    tenant_session_epoch_matches,
)
from app.login_provider.runtime import require_login_provider
from app.models import Admin, Tenant, TenantAdmin
from app.services.common import AuthService

_COOKIE = "__Host-novus-wecom-browser"
_STATE_TTL = 300
_TICKET_TTL = 90


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _browser_cookie(request: Request) -> str:
    cookie = request.cookies.get(_COOKIE, "")
    if not cookie or len(cookie) > 128:
        raise HTTPException(400, "浏览器凭据缺失")
    return cookie


def _safe_ticket_data(data: dict, bundle, request):
    if data.get("side") != bundle.side or data.get("tenant_id") != bundle.tenant_id:
        raise HTTPException(400, "登录流程已失效")
    if data.get("host") != bundle.host or data.get("browser") != _digest(
        _browser_cookie(request)
    ):
        raise HTTPException(400, "登录流程已失效")


async def _session_jti(request: Request, side: str) -> str:
    token = request.headers.get("authorization", "")
    if not token.startswith("Bearer "):
        raise HTTPException(401, "管理员会话无效")
    scope = TOKEN_SCOPE_ADMIN if side == "admin" else TOKEN_SCOPE_TENANT_ADMIN
    payload = await get_token_payload_with_scope(token[7:], scope, TOKEN_TYPE_ACCESS)
    if not payload or not payload.get("jti"):
        raise HTTPException(401, "管理员会话无效")
    return str(payload["jti"])


async def _assert_binding_session(
    db,
    request: Request,
    side: str,
    tenant_id: int | None,
    admin_id: int,
    expected_jti: str,
) -> None:
    if await _session_jti(request, side) != expected_jti:
        raise HTTPException(401, "管理员会话已变更")
    token = request.headers.get("authorization", "")[7:]
    scope = TOKEN_SCOPE_ADMIN if side == "admin" else TOKEN_SCOPE_TENANT_ADMIN
    payload = await get_token_payload_with_scope(token, scope, TOKEN_TYPE_ACCESS)
    if not payload or str(payload.get("sub")) != str(admin_id):
        raise HTTPException(401, "管理员会话已变更")
    if side == "tenant":
        result = await db.execute(
            select(TenantAdmin, Tenant.session_revocation_epoch)
            .join(Tenant, Tenant.id == TenantAdmin.tenant_id)
            .where(
                TenantAdmin.id == admin_id,
                TenantAdmin.tenant_id == tenant_id,
                TenantAdmin.is_active.is_(True),
                TenantAdmin.is_deleted.is_(False),
                Tenant.is_active.is_(True),
                Tenant.is_deleted.is_(False),
            )
        )
        identity = result.one_or_none()
        if identity is None or not tenant_session_epoch_matches(payload, identity[1]):
            raise HTTPException(401, "管理员会话已变更")
        return
    result = await db.execute(
        select(Admin).where(
            Admin.id == admin_id,
            Admin.is_active.is_(True),
            Admin.is_deleted.is_(False),
        )
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(401, "管理员会话已变更")


async def start_flow(
    db,
    request: Request,
    response: Response,
    side: str,
    *,
    action: str = "login",
    admin_id: int | None = None,
    already_limited: bool = False,
    router_mode: str = "hash",
):
    if not already_limited:
        limited = await check_login_rate_limit(request)
        if limited:
            return limited
    bundle = await require_login_provider(db, request, side)
    config = await bundle.provider.available_config(
        db, side, bundle.tenant_id, bundle.host
    )
    if config is None:
        raise HTTPException(404, "登录提供方不可用")
    if action not in {"login", "bind"} or (action == "bind" and admin_id is None):
        raise HTTPException(400, "登录动作无效")
    if router_mode not in {"hash", "history"}:
        raise HTTPException(400, "路由模式无效")
    browser = secrets.token_urlsafe(32)
    state = secrets.token_urlsafe(32)
    jti = await _session_jti(request, side) if action == "bind" else None
    data = {
        "side": side,
        "tenant_id": bundle.tenant_id,
        "host": bundle.host,
        "revision": config["revision"],
        "action": action,
        "admin_id": admin_id,
        "jti": jti,
        "browser": _digest(browser),
        "router_mode": router_mode,
    }
    await get_redis_client().set(
        f"login-provider:state:{_digest(state)}", json.dumps(data), ex=_STATE_TTL
    )
    response.set_cookie(
        _COOKIE,
        browser,
        max_age=_STATE_TTL,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    callback = f"https://{bundle.host}/api/public/login-provider/{side}/callback"
    return {"authorize_url": bundle.provider.authorize_url(config, state, callback)}


async def finish_callback(db, request: Request, side: str, code: str, state: str):
    bundle = await require_login_provider(db, request, side)
    if not state or len(state) > 128:
        raise HTTPException(400, "登录流程已失效")
    browser = _browser_cookie(request)
    state_key = f"login-provider:state:{_digest(state)}"
    raw = await get_redis_client().eval(
        """
        local value = redis.call('GET', KEYS[1])
        if not value then return nil end
        local ok, data = pcall(cjson.decode, value)
        if not ok or data['browser'] ~= ARGV[1] then return nil end
        redis.call('DEL', KEYS[1])
        return value
        """,
        1,
        state_key,
        _digest(browser),
    )
    if not raw:
        raise HTTPException(400, "登录流程已失效")
    data = json.loads(raw)
    _safe_ticket_data(data, bundle, request)
    if data.get("action") not in {"login", "bind"}:
        raise HTTPException(400, "登录动作无效")
    if data["action"] == "bind" and (
        not isinstance(data.get("admin_id"), int) or not data.get("jti")
    ):
        raise HTTPException(400, "登录流程已失效")
    config = await bundle.provider.available_config(
        db, side, bundle.tenant_id, bundle.host
    )
    if config is None or config["revision"] != data["revision"]:
        raise HTTPException(400, "登录配置已变更")
    config = dict(config)
    try:
        userid = await bundle.provider.fetch_userid(config, code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    # Revocation or configuration changes during the upstream request also fail closed.
    # Use a fresh transaction snapshot after the network round trip.
    await db.rollback()
    bundle = await require_login_provider(db, request, side)
    current = await bundle.provider.available_config(
        db, side, bundle.tenant_id, bundle.host
    )
    if current is None or current["revision"] != data["revision"]:
        raise HTTPException(400, "登录配置已变更")
    data["userid"] = userid
    data["corp_id"] = config["corp_id"]
    ticket = secrets.token_urlsafe(32)
    await get_redis_client().set(
        f"login-provider:ticket:{_digest(ticket)}", json.dumps(data), ex=_TICKET_TTL
    )
    page = "/admin/profile" if side == "admin" else "/tenant/profile"
    if data["action"] == "login":
        page = "/admin/login" if side == "admin" else "/tenant/login"
    route = f"{page}?wecom_ticket={ticket}"
    target = f"/#{route}" if data.get("router_mode") == "hash" else route
    response = RedirectResponse(target, status_code=303)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    return response


async def consume_ticket(
    db,
    request: Request,
    side: str,
    ticket: str,
    *,
    action: str,
    admin_id: int | None = None,
):
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    bundle = await require_login_provider(db, request, side)
    if not ticket or len(ticket) > 128:
        raise HTTPException(400, "登录凭据无效")
    browser = _browser_cookie(request)
    ticket_key = f"login-provider:ticket:{_digest(ticket)}"
    raw = await get_redis_client().eval(
        """
        local value = redis.call('GET', KEYS[1])
        if not value then return nil end
        local ok, data = pcall(cjson.decode, value)
        if not ok or data['browser'] ~= ARGV[1] then return nil end
        redis.call('DEL', KEYS[1])
        return value
        """,
        1,
        ticket_key,
        _digest(browser),
    )
    if not raw:
        raise HTTPException(400, "登录凭据已失效")
    data = json.loads(raw)
    _safe_ticket_data(data, bundle, request)
    if data.get("action") != action:
        raise HTTPException(400, "登录动作无效")
    if action == "bind" and admin_id != data.get("admin_id"):
        raise HTTPException(401, "管理员会话已变更")
    # Serialize exchange against writes to this application's configuration.
    if await bundle.provider.lock_config(db, side, bundle.tenant_id) is None:
        raise HTTPException(400, "登录配置已变更")
    bundle = await require_login_provider(db, request, side)
    config = await bundle.provider.available_config(
        db, side, bundle.tenant_id, bundle.host
    )
    if (
        config is None
        or config["revision"] != data.get("revision")
        or config["corp_id"] != data.get("corp_id")
    ):
        raise HTTPException(400, "登录配置已变更")
    if action == "bind":
        await _assert_binding_session(
            db, request, side, bundle.tenant_id, admin_id, data.get("jti")
        )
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
            await db.rollback()
            raise HTTPException(409, "企业微信成员已被其他管理员绑定") from exc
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
        raise HTTPException(403, "企业微信成员尚未绑定管理员")
    auth = AuthService(db)
    if side == "admin":
        result = await db.execute(
            select(Admin).where(
                Admin.id == admin_id,
                Admin.is_active.is_(True),
                Admin.is_deleted.is_(False),
            )
        )
        admin = result.scalar_one_or_none()
        if admin is None or await auth._is_account_locked(admin.id, "admin"):
            raise HTTPException(403, "管理员账号不可用")
        await auth._reset_admin_login_failures(admin.id)
        return await auth._issue_admin_login_tokens(
            admin,
            client_ip=get_request_client_ip(request),
            log_event="admin.login.wecom.success",
        )
    result = await db.execute(
        select(TenantAdmin).where(
            TenantAdmin.id == admin_id,
            TenantAdmin.tenant_id == bundle.tenant_id,
            TenantAdmin.is_active.is_(True),
            TenantAdmin.is_deleted.is_(False),
        )
    )
    admin = result.scalar_one_or_none()
    if admin is None or await auth._is_account_locked(admin.id, "tenant_admin"):
        raise HTTPException(403, "管理员账号不可用")
    await auth._reset_login_failures(admin.id, "tenant_admin")
    return await auth._issue_tenant_admin_login_tokens(
        admin,
        client_ip=get_request_client_ip(request),
        log_event="tenant_admin.login.wecom.success",
    )
