"""中文: 解析已启用的可信登录提供方。 EN: Resolve enabled and trusted login providers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domains import parse_http_origin
from app.core.i18n import _
from app.core.scope import ScopeChecker
from app.login_provider.wecom_provider import WeComLoginProvider
from app.middleware.tenant import get_tenant_context, is_platform_host
from app.models import Tenant, TenantDomain
from app.models.system.plugin import Plugin
from app.models.system.resource_tenant_assignment import ResourceTenantAssignment
from app.plugins.runtime_gate import evaluate_plugin_runtime_gate

_WECOM_PLUGIN = "wecom-admin-login"
_PROVIDER_CAPABILITIES = {"db:own_tables", "http:outbound"}


@dataclass(frozen=True)
class LoginProviderBundle:
    plugin_name: str
    provider: WeComLoginProvider
    side: str
    tenant_id: int | None
    host: str
    grant_stamp: str


def request_login_scope(request: Request, side: str) -> tuple[int | None, str]:
    authority = parse_http_origin(
        f"{request.url.scheme}://{request.headers.get('host', '')}"
    )
    if (
        authority is None
        or authority.scheme != "https"
        or authority.port not in {None, 443}
        or ":" in authority.host
    ):
        raise HTTPException(404, _("common.not_found"))
    if request.method not in {"GET", "HEAD"} and (
        origin_header := request.headers.get("origin")
    ):
        origin = parse_http_origin(origin_header)
        if origin is None or origin.normalized != authority.normalized:
            raise HTTPException(403, _("common.forbidden"))
    host = authority.host
    if side == "admin":
        if not is_platform_host(host):
            raise HTTPException(404, _("common.not_found"))
        return None, host
    if side != "tenant":
        raise HTTPException(404, _("common.not_found"))
    tenant = get_tenant_context(request)
    if (
        not tenant
        or not tenant.is_resolved
        or tenant.tenant_id is None
        or is_platform_host(host)
    ):
        raise HTTPException(404, _("common.not_found"))
    return tenant.tenant_id, host


async def resolve_login_provider(
    db: AsyncSession,
    request: Request,
    side: str,
    *,
    locked: bool = False,
) -> LoginProviderBundle | None:
    tenant_id, host = request_login_scope(request, side)
    plugin_query = select(Plugin.id, Plugin.updated_at, Plugin.enabled_at).where(
        Plugin.name == _WECOM_PLUGIN, Plugin.is_deleted.is_(False)
    )
    if locked:
        plugin_query = plugin_query.with_for_update(of=Plugin, read=True)
    plugin = (await db.execute(plugin_query)).one_or_none()
    if plugin is None:
        return None

    gate = await evaluate_plugin_runtime_gate(db, _WECOM_PLUGIN, tenant_id=tenant_id)
    if (
        not gate.allowed
        or gate.plugin_id != plugin.id
        or not _PROVIDER_CAPABILITIES.issubset(gate.granted_capabilities)
    ):
        return None
    if side == "admin" and not ScopeChecker.is_visible_to_admin(
        gate.plugin_scope or ""
    ):
        return None

    stamp = tuple(plugin)
    if side == "tenant":
        # 中文: 企业始终需要平台的明确分配，即使插件作用域被改成全体企业。
        # EN: Always require an explicit tenant assignment, even if the plugin scope changes.
        grant_query = select(
            ResourceTenantAssignment.id, ResourceTenantAssignment.updated_at
        ).where(
            ResourceTenantAssignment.resource_type == "plugin",
            ResourceTenantAssignment.resource_id == plugin.id,
            ResourceTenantAssignment.tenant_id == tenant_id,
            ResourceTenantAssignment.is_active.is_(True),
            ResourceTenantAssignment.is_deleted.is_(False),
        )
        if locked:
            grant_query = grant_query.with_for_update(
                of=ResourceTenantAssignment, read=True
            )
        grant = (await db.execute(grant_query)).one_or_none()
        if grant is None:
            return None
        domain_query = (
            select(
                TenantDomain.id,
                TenantDomain.verified_at,
                Tenant.session_revocation_epoch,
            )
            .join(Tenant, Tenant.id == TenantDomain.tenant_id)
            .where(
                TenantDomain.tenant_id == tenant_id,
                func.lower(func.rtrim(TenantDomain.domain, ".")) == host,
                TenantDomain.is_verified.is_(True),
                TenantDomain.is_deleted.is_(False),
                Tenant.is_active.is_(True),
                Tenant.is_deleted.is_(False),
            )
        )
        if locked:
            domain_query = domain_query.with_for_update(of=TenantDomain, read=True)
        domain = (await db.execute(domain_query)).one_or_none()
        if domain is None:
            return None
        stamp += (*grant, *domain)

    # 中文: 认证提供方在宿主中静态注册，插件清单不能指定可签发管理员会话的代码。
    # EN: Only the host registers this provider; a plugin manifest cannot select code for session issuance.
    return LoginProviderBundle(
        _WECOM_PLUGIN,
        WeComLoginProvider(),
        side,
        tenant_id,
        host,
        hashlib.sha256(repr(stamp).encode()).hexdigest(),
    )


async def require_login_provider(db, request, side, *, locked=False):
    bundle = await resolve_login_provider(db, request, side, locked=locked)
    if bundle is None:
        raise HTTPException(404, _("common.not_found"))
    return bundle
