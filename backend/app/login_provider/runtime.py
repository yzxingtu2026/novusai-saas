"""Resolve enabled plugin login providers without exposing their secrets."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domains import normalize_host_header
from app.core.scope import ScopeChecker
from app.middleware.tenant import get_tenant_context, is_platform_host
from app.models import Tenant, TenantDomain
from app.models.system.plugin import Plugin
from app.plugins.module_loader import load_plugin_handler
from app.plugins.runtime_gate import evaluate_plugin_runtime_gate


@dataclass(frozen=True)
class LoginProviderBundle:
    plugin_name: str
    provider: object
    side: str
    tenant_id: int | None
    host: str


def _provider_extensions(manifest: dict, side: str):
    custom = (manifest.get("extensions") or {}).get("custom") or []
    for item in custom:
        if item.get("type") != "login_provider":
            continue
        data = item.get("data") or {}
        if side in (data.get("public_endpoints") or []):
            yield data.get("entry_point")


def request_login_scope(request: Request, side: str) -> tuple[int | None, str]:
    host = normalize_host_header(request.headers.get("host", ""))
    if not host or request.url.scheme != "https":
        raise HTTPException(404, "登录提供方不可用")
    if side == "admin":
        if not is_platform_host(host):
            raise HTTPException(404, "登录提供方不可用")
        return None, host
    if side != "tenant":
        raise HTTPException(404, "登录提供方不可用")
    tenant = get_tenant_context(request)
    if not tenant or not tenant.is_resolved or tenant.domain_type != "custom":
        raise HTTPException(404, "登录提供方不可用")
    return tenant.tenant_id, host


async def resolve_login_provider(
    db: AsyncSession,
    request: Request,
    side: str,
) -> LoginProviderBundle | None:
    tenant_id, host = request_login_scope(request, side)
    if side == "tenant":
        verified = await db.execute(
            select(TenantDomain.id)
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
        if verified.scalar_one_or_none() is None:
            return None
    rows = await db.execute(
        select(Plugin.name, Plugin.manifest).where(Plugin.is_deleted.is_(False))
    )
    for name, manifest in rows.all():
        for entry_point in _provider_extensions(manifest or {}, side):
            if not isinstance(entry_point, str) or not entry_point:
                continue
            gate = await evaluate_plugin_runtime_gate(
                db,
                name,
                tenant_id=tenant_id,
                require_enabled=True,
                enforce_scope=True,
            )
            if not gate.allowed:
                continue
            if side == "admin" and not ScopeChecker.is_visible_to_admin(
                gate.plugin_scope or ""
            ):
                continue
            provider_type = load_plugin_handler(name, entry_point)
            if provider_type is None:
                continue
            return LoginProviderBundle(name, provider_type(), side, tenant_id, host)
    return None


async def require_login_provider(db, request, side):
    bundle = await resolve_login_provider(db, request, side)
    if bundle is None:
        raise HTTPException(404, "登录提供方不可用")
    return bundle
