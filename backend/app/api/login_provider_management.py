"""Authenticated configuration and binding endpoints for plugin login providers."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import ActiveAdmin, ActiveTenantAdmin, DbSession
from app.core.domains import normalize_configured_host, normalize_hostname
from app.core.rate_limit import check_login_rate_limit
from app.core.response import success
from app.core.security import verify_password
from app.login_provider.flows import consume_ticket, start_flow
from app.login_provider.runtime import require_login_provider
from app.models import TenantDomain
from app.plugins.api_dispatcher import _check_plugin_permission
from app.rbac.decorators import auth_only

admin_router = APIRouter(prefix="/login-provider", tags=["管理员登录提供方"])
tenant_router = APIRouter(prefix="/login-provider", tags=["企业登录提供方"])


class ConfigUpdate(BaseModel):
    corp_id: str = Field(min_length=1, max_length=128)
    agent_id: str = Field(min_length=1, max_length=64)
    secret: str | None = Field(default=None, max_length=4096)
    callback_host: str = Field(min_length=1, max_length=253)
    enabled: bool = False


class PasswordCheck(BaseModel):
    password: str
    router_mode: str = "hash"


class BindingExchange(BaseModel):
    ticket: str


async def _require_config_permission(db, side: str, admin, tenant_id: int | None):
    is_privileged = admin.is_super if side == "admin" else admin.is_owner
    if is_privileged:
        return
    permission = (
        "wecom_login_config:configure"
        if side == "admin"
        else "wecom_login_config_tenant:configure"
    )
    allowed = await _check_plugin_permission(
        db,
        "wecom-admin-login",
        permission,
        admin.id,
        "admin" if side == "admin" else "tenant_admin",
        tenant_id,
    )
    if not allowed:
        raise HTTPException(403, "缺少企业微信登录配置权限")


def _verify_password(admin, password: str):
    if not password or not verify_password(password, admin.password_hash):
        raise HTTPException(403, "原账号密码校验失败")


async def _domains(db, side, tenant_id):
    if side == "admin":
        return sorted(
            {normalize_configured_host(x) for x in settings.platform_domains_list}
        )
    rows = await db.execute(
        select(TenantDomain.domain).where(
            TenantDomain.tenant_id == tenant_id,
            TenantDomain.is_verified.is_(True),
            TenantDomain.is_deleted.is_(False),
        )
    )
    return sorted({normalize_hostname(domain) for domain in rows.scalars()})


async def _config_info(db, request, side, admin):
    bundle = await require_login_provider(db, request, side)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    domains = await _domains(db, side, bundle.tenant_id)
    row = await bundle.provider.get_config(db, side, bundle.tenant_id)
    config = None
    if row:
        config = {
            "corp_id": row["corp_id"],
            "agent_id": row["agent_id"],
            "callback_host": row["callback_host"],
            "enabled": row["enabled"],
            "secret_set": bool(row["secret_ciphertext"]),
        }
    return {
        "config": config,
        "domains": domains,
        "callback_path": f"https://{bundle.host}/api/public/login-provider/{side}/callback",
    }


async def _save_config(db, request, side, admin, body: ConfigUpdate):
    bundle = await require_login_provider(db, request, side)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    try:
        host = normalize_hostname(body.callback_host)
    except ValueError as exc:
        raise HTTPException(400, "回调域名无效") from exc
    if host != bundle.host or host not in await _domains(db, side, bundle.tenant_id):
        raise HTTPException(400, "回调域名未经验证或不可信")
    try:
        result = await bundle.provider.save_config(
            db,
            side,
            bundle.tenant_id,
            corp_id=body.corp_id.strip(),
            agent_id=body.agent_id.strip(),
            secret=body.secret,
            callback_host=host,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    await db.commit()
    return result


async def _test_config(db, request, side, admin):
    bundle = await require_login_provider(db, request, side)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    row = await bundle.provider.get_config(db, side, bundle.tenant_id)
    if row is None:
        raise HTTPException(404, "尚未配置应用")
    return {
        "credentials_valid": bool(await bundle.provider.test_connection(row)),
        "callback_verified": False,
    }


async def _binding(db, request, side, admin):
    bundle = await require_login_provider(db, request, side)
    row = await bundle.provider.binding(db, side, bundle.tenant_id, admin.id)
    return {
        "bound": bool(row),
        "corp_id": row["corp_id"] if row else None,
        "userid": row["userid"] if row else None,
    }


async def _unbind(db, request, side, admin, body: PasswordCheck):
    limited = await check_login_rate_limit(request)
    if limited:
        raise HTTPException(429, "请求过于频繁")
    bundle = await require_login_provider(db, request, side)
    _verify_password(admin, body.password)
    await bundle.provider.unbind(db, side, bundle.tenant_id, admin.id)
    await db.commit()
    return {"bound": False}


@admin_router.get("/config")
@auth_only
async def admin_config(request: Request, db: DbSession, admin: ActiveAdmin):
    return success(data=await _config_info(db, request, "admin", admin))


@admin_router.put("/config")
@auth_only
async def save_admin_config(
    request: Request, db: DbSession, admin: ActiveAdmin, body: ConfigUpdate
):
    return success(data=await _save_config(db, request, "admin", admin, body))


@admin_router.post("/test")
@auth_only
async def test_admin_config(request: Request, db: DbSession, admin: ActiveAdmin):
    return success(data=await _test_config(db, request, "admin", admin))


@admin_router.get("/binding")
@auth_only
async def admin_binding(request: Request, db: DbSession, admin: ActiveAdmin):
    return success(data=await _binding(db, request, "admin", admin))


@admin_router.delete("/binding")
@auth_only
async def unbind_admin(
    request: Request, db: DbSession, admin: ActiveAdmin, body: PasswordCheck
):
    return success(data=await _unbind(db, request, "admin", admin, body))


@admin_router.post("/binding/start")
@auth_only
async def start_admin_binding(
    request: Request,
    response: Response,
    db: DbSession,
    admin: ActiveAdmin,
    body: PasswordCheck,
):
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    _verify_password(admin, body.password)
    result = await start_flow(
        db,
        request,
        response,
        "admin",
        action="bind",
        admin_id=admin.id,
        already_limited=True,
        router_mode=body.router_mode,
    )
    return result if isinstance(result, Response) else success(data=result)


@admin_router.post("/binding/exchange")
@auth_only
async def exchange_admin_binding(
    request: Request, db: DbSession, admin: ActiveAdmin, body: BindingExchange
):
    result = await consume_ticket(
        db, request, "admin", body.ticket, action="bind", admin_id=admin.id
    )
    if isinstance(result, Response):
        return result
    await db.commit()
    return success(data=result)


@tenant_router.get("/config")
@auth_only
async def tenant_config(request: Request, db: DbSession, admin: ActiveTenantAdmin):
    return success(data=await _config_info(db, request, "tenant", admin))


@tenant_router.put("/config")
@auth_only
async def save_tenant_config(
    request: Request, db: DbSession, admin: ActiveTenantAdmin, body: ConfigUpdate
):
    return success(data=await _save_config(db, request, "tenant", admin, body))


@tenant_router.post("/test")
@auth_only
async def test_tenant_config(request: Request, db: DbSession, admin: ActiveTenantAdmin):
    return success(data=await _test_config(db, request, "tenant", admin))


@tenant_router.get("/binding")
@auth_only
async def tenant_binding(request: Request, db: DbSession, admin: ActiveTenantAdmin):
    return success(data=await _binding(db, request, "tenant", admin))


@tenant_router.delete("/binding")
@auth_only
async def unbind_tenant(
    request: Request, db: DbSession, admin: ActiveTenantAdmin, body: PasswordCheck
):
    return success(data=await _unbind(db, request, "tenant", admin, body))


@tenant_router.post("/binding/start")
@auth_only
async def start_tenant_binding(
    request: Request,
    response: Response,
    db: DbSession,
    admin: ActiveTenantAdmin,
    body: PasswordCheck,
):
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    _verify_password(admin, body.password)
    result = await start_flow(
        db,
        request,
        response,
        "tenant",
        action="bind",
        admin_id=admin.id,
        already_limited=True,
        router_mode=body.router_mode,
    )
    return result if isinstance(result, Response) else success(data=result)


@tenant_router.post("/binding/exchange")
@auth_only
async def exchange_tenant_binding(
    request: Request, db: DbSession, admin: ActiveTenantAdmin, body: BindingExchange
):
    result = await consume_ticket(
        db, request, "tenant", body.ticket, action="bind", admin_id=admin.id
    )
    if isinstance(result, Response):
        return result
    await db.commit()
    return success(data=result)
