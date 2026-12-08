"""Authenticated configuration and binding endpoints for plugin login providers."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.deps import ActiveAdmin, ActiveTenantAdmin, DbSession
from app.core.domains import normalize_configured_host, normalize_hostname
from app.core.i18n import _
from app.core.rate_limit import check_login_rate_limit
from app.core.response import success
from app.core.security import verify_password
from app.exceptions.base import AppException
from app.login_provider.domain_proof import list_domain_proofs, save_domain_proof
from app.login_provider.domain_proof_validation import (
    MAX_PROOF_BASE64_LENGTH,
    MAX_PROOF_FILENAME_LENGTH,
    InvalidDomainProof,
    validate_proof_file,
)
from app.login_provider.flows import (
    clear_exchange_cookie,
    consume_ticket,
    regular_admin_claims,
    start_flow,
)
from app.login_provider.runtime import lock_wecom_config_domain, require_login_provider
from app.login_provider.wecom_provider import WeComProviderError
from app.models import TenantDomain
from app.models.auth.tenant_admin_role import TenantAdminRole
from app.plugins.api_dispatcher import _check_plugin_permission
from app.rbac.decorators import auth_only
from app.rbac.services.permission_service import PermissionService

admin_router = APIRouter(prefix="/login-provider", tags=["管理员登录提供方"])
tenant_router = APIRouter(prefix="/login-provider", tags=["企业登录提供方"])


class ConfigUpdate(BaseModel):
    corp_id: str = Field(min_length=1, max_length=128)
    agent_id: str = Field(min_length=1, max_length=64)
    secret: str | None = Field(default=None, max_length=4096)
    callback_host: str = Field(min_length=1, max_length=253)
    enabled: bool = False


class PasswordCheck(BaseModel):
    password: str = Field(max_length=1024)


class DomainProofUpload(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    filename: str = Field(min_length=1, max_length=MAX_PROOF_FILENAME_LENGTH)
    content_base64: str = Field(min_length=1, max_length=MAX_PROOF_BASE64_LENGTH)


_CONFIG_FAILURE_REASONS = {
    "provider_bad_domain": "invalid_callback_domain",
    "provider_bad_ip": "untrusted_ip",
    "provider_bad_credentials": "invalid_credentials",
    "provider_bad_identity": "invalid_application",
    "provider_application_unavailable": "invalid_application",
    "provider_secret_for_new_identity": "secret_required",
    "provider_secret_required": "secret_required",
    "provider_config_conflict": "config_conflict",
    "provider_unavailable": "connection_failed",
}


def _config_rejection(message: str, reason: str) -> AppException:
    return AppException(
        message=message, code=4000, status_code=400, data={"reason": reason}
    )


async def _has_config_permission(
    db,
    side: str,
    admin,
    tenant_id: int | None,
    action: str,
    *,
    projected_role_id: int | None = None,
) -> bool:
    if projected_role_id is not None:
        if side != "tenant" or tenant_id is None:
            return False
        result = await db.execute(
            select(TenantAdminRole)
            .where(
                TenantAdminRole.id == projected_role_id,
                TenantAdminRole.tenant_id == tenant_id,
                TenantAdminRole.is_active.is_(True),
                TenantAdminRole.is_deleted.is_(False),
            )
            .options(selectinload(TenantAdminRole.permissions))
        )
        role = result.scalar_one_or_none()
        plan = await PermissionService(db)._get_tenant_plan_permissions(tenant_id)
        code = f"plugin.wecom-admin-login.wecom_login_config_tenant:{action}"
        return bool(
            role
            and plan
            and code in plan[0]
            and any(
                p.code == code and p.is_enabled and not p.is_deleted
                for p in role.permissions
            )
        )
    if side == "admin" and admin.is_super:
        return True
    resource = "wecom_login_config" if side == "admin" else "wecom_login_config_tenant"
    return await _check_plugin_permission(
        db,
        "wecom-admin-login",
        f"{resource}:{action}",
        admin.id,
        "admin" if side == "admin" else "tenant_admin",
        tenant_id,
    )


async def _require_config_permission(db, side: str, admin, tenant_id: int | None):
    if not await _has_config_permission(db, side, admin, tenant_id, "configure"):
        raise HTTPException(403, _("wecom_login.configure_denied"))


def _verify_password(admin, password: str):
    try:
        valid = bool(password) and verify_password(password, admin.password_hash)
    except ValueError:
        # 中文: 无法由当前哈希实现校验的输入视为密码错误。
        # EN: Treat input the current hash implementation cannot verify as invalid credentials.
        valid = False
    if not valid:
        raise HTTPException(403, _("wecom_login.password_invalid"))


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
    claims = (
        await regular_admin_claims(
            request, side, admin.id, allow_impersonation=side == "tenant"
        )
        or {}
    )
    bundle = await require_login_provider(db, request, side)
    impersonated = side == "tenant" and "impersonated_by" in claims
    projected_role_id = None
    if impersonated and "impersonate_role_id" in claims:
        role_id = claims["impersonate_role_id"]
        if type(role_id) is not int or role_id <= 0:
            raise HTTPException(403, _("wecom_login.configure_denied"))
        projected_role_id = role_id
    can_configure = await _has_config_permission(
        db,
        side,
        admin,
        bundle.tenant_id,
        "configure",
        projected_role_id=projected_role_id,
    )
    if not can_configure and not await _has_config_permission(
        db,
        side,
        admin,
        bundle.tenant_id,
        "view",
        projected_role_id=projected_role_id,
    ):
        raise HTTPException(403, _("wecom_login.configure_denied"))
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
        "domain_proofs": await list_domain_proofs(db, side, bundle.tenant_id, domains),
        "can_configure": can_configure and not impersonated,
        "read_only_reason": "platform_impersonation" if impersonated else None,
        "callback_path": f"https://{row['callback_host'] if row else bundle.host}/api/public/login-provider/{side}/callback",
    }


async def _upload_domain_proof(db, request, side, admin, body: DomainProofUpload):
    await regular_admin_claims(request, side, admin.id)
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    bundle = await require_login_provider(db, request, side, locked=True)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    try:
        host = normalize_hostname(body.host)
    except ValueError:
        raise _config_rejection(
            _("wecom_login.callback_invalid"), "invalid_callback_domain"
        ) from None
    if not await lock_wecom_config_domain(db, bundle.tenant_id, host):
        raise _config_rejection(
            _("wecom_login.callback_untrusted"), "invalid_callback_domain"
        )
    try:
        content = validate_proof_file(body.filename, body.content_base64)
    except InvalidDomainProof as exc:
        message = (
            "wecom_login.domain_proof_filename_invalid"
            if exc.filename
            else "wecom_login.domain_proof_content_invalid"
        )
        raise _config_rejection(_(message), "invalid_domain_proof") from None
    proof = await save_domain_proof(
        db, side, bundle.tenant_id, host, body.filename, content
    )
    await db.commit()
    return proof


async def _save_config(db, request, side, admin, body: ConfigUpdate):
    await regular_admin_claims(request, side, admin.id)
    bundle = await require_login_provider(db, request, side)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    try:
        host = normalize_hostname(body.callback_host)
    except ValueError:
        raise _config_rejection(
            _("wecom_login.callback_invalid"), "invalid_callback_domain"
        ) from None
    if host not in await _domains(db, side, bundle.tenant_id):
        raise _config_rejection(
            _("wecom_login.callback_untrusted"), "invalid_callback_domain"
        )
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
    except WeComProviderError as exc:
        reason = _CONFIG_FAILURE_REASONS.get(exc.reason)
        if reason is not None:
            raise _config_rejection(str(exc), reason) from None
        raise _config_rejection(
            _("wecom_login.provider_unavailable"), "connection_failed"
        ) from None
    live = await require_login_provider(db, request, side)
    if live.grant_stamp != bundle.grant_stamp:
        raise HTTPException(409, _("wecom_login.flow_invalid"))
    await db.commit()
    return result


async def _test_config(db, request, side, admin):
    await regular_admin_claims(request, side, admin.id)
    bundle = await require_login_provider(db, request, side)
    await _require_config_permission(db, side, admin, bundle.tenant_id)
    row = await bundle.provider.get_config(db, side, bundle.tenant_id)
    if row is None:
        raise HTTPException(404, _("wecom_login.not_configured"))
    limited = await check_login_rate_limit(request)
    if limited:
        return limited
    reason = None
    try:
        valid = bool(await bundle.provider.test_connection(row))
    except WeComProviderError as exc:
        valid = False
        reason = _CONFIG_FAILURE_REASONS.get(exc.reason, "connection_failed")
    return {
        "credentials_valid": valid,
        "callback_verified": False,
        "reason": reason,
    }


async def _binding(db, request, side, admin):
    await regular_admin_claims(request, side, admin.id)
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
        return limited
    await regular_admin_claims(request, side, admin.id)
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
    result = await _save_config(db, request, "admin", admin, body)
    return result if isinstance(result, Response) else success(data=result)


@admin_router.put("/domain-proof")
@auth_only
async def upload_admin_domain_proof(
    request: Request, db: DbSession, admin: ActiveAdmin, body: DomainProofUpload
):
    result = await _upload_domain_proof(db, request, "admin", admin, body)
    return result if isinstance(result, Response) else success(data=result)


@admin_router.post("/test")
@auth_only
async def test_admin_config(request: Request, db: DbSession, admin: ActiveAdmin):
    result = await _test_config(db, request, "admin", admin)
    return result if isinstance(result, Response) else success(data=result)


@admin_router.get("/binding")
@auth_only
async def admin_binding(request: Request, db: DbSession, admin: ActiveAdmin):
    return success(data=await _binding(db, request, "admin", admin))


@admin_router.delete("/binding")
@auth_only
async def unbind_admin(
    request: Request, db: DbSession, admin: ActiveAdmin, body: PasswordCheck
):
    result = await _unbind(db, request, "admin", admin, body)
    return result if isinstance(result, Response) else success(data=result)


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
    await regular_admin_claims(request, "admin", admin.id)
    _verify_password(admin, body.password)
    result = await start_flow(
        db,
        request,
        response,
        "admin",
        action="bind",
        admin_id=admin.id,
        already_limited=True,
    )
    return result if isinstance(result, Response) else success(data=result)


@admin_router.post("/binding/exchange")
@auth_only
async def exchange_admin_binding(
    request: Request, response: Response, db: DbSession, admin: ActiveAdmin
):
    result = await consume_ticket(
        db, request, "admin", action="bind", admin_id=admin.id
    )
    if isinstance(result, Response):
        return result
    await db.commit()
    clear_exchange_cookie(response, "admin")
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
    result = await _save_config(db, request, "tenant", admin, body)
    return result if isinstance(result, Response) else success(data=result)


@tenant_router.put("/domain-proof")
@auth_only
async def upload_tenant_domain_proof(
    request: Request,
    db: DbSession,
    admin: ActiveTenantAdmin,
    body: DomainProofUpload,
):
    result = await _upload_domain_proof(db, request, "tenant", admin, body)
    return result if isinstance(result, Response) else success(data=result)


@tenant_router.post("/test")
@auth_only
async def test_tenant_config(request: Request, db: DbSession, admin: ActiveTenantAdmin):
    result = await _test_config(db, request, "tenant", admin)
    return result if isinstance(result, Response) else success(data=result)


@tenant_router.get("/binding")
@auth_only
async def tenant_binding(request: Request, db: DbSession, admin: ActiveTenantAdmin):
    return success(data=await _binding(db, request, "tenant", admin))


@tenant_router.delete("/binding")
@auth_only
async def unbind_tenant(
    request: Request, db: DbSession, admin: ActiveTenantAdmin, body: PasswordCheck
):
    result = await _unbind(db, request, "tenant", admin, body)
    return result if isinstance(result, Response) else success(data=result)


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
    await regular_admin_claims(request, "tenant", admin.id)
    _verify_password(admin, body.password)
    result = await start_flow(
        db,
        request,
        response,
        "tenant",
        action="bind",
        admin_id=admin.id,
        already_limited=True,
    )
    return result if isinstance(result, Response) else success(data=result)


@tenant_router.post("/binding/exchange")
@auth_only
async def exchange_tenant_binding(
    request: Request, response: Response, db: DbSession, admin: ActiveTenantAdmin
):
    result = await consume_ticket(
        db, request, "tenant", action="bind", admin_id=admin.id
    )
    if isinstance(result, Response):
        return result
    await db.commit()
    clear_exchange_cookie(response, "tenant")
    return success(data=result)
