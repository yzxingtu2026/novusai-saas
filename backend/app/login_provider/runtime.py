"""中文: 解析已启用的可信登录提供方。 EN: Resolve enabled and trusted login providers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import and_, func, literal_column, or_, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.domains import parse_http_origin
from app.core.i18n import _
from app.core.scope import ScopeChecker
from app.login_provider.wecom_provider import WeComLoginProvider
from app.middleware.tenant import get_tenant_context, is_platform_host
from app.models import Permission, Tenant, TenantDomain
from app.models.system.plugin import Plugin
from app.models.system.resource_tenant_assignment import ResourceTenantAssignment
from app.models.tenant.tenant_plan import TenantPlan, tenant_plan_permissions
from app.plugins.runtime_gate import evaluate_plugin_runtime_gate
from app.rbac.services.permission_service import PermissionService

WECOM_PLUGIN_NAME = "wecom-admin-login"
WECOM_PROVIDER_CAPABILITIES = frozenset({"db:own_tables", "http:outbound"})
_TENANT_CONFIG_CODES = {
    "plugin.wecom-admin-login.wecom_login_config_tenant:view",
    "plugin.wecom-admin-login.wecom_login_config_tenant:configure",
}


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


async def _wecom_grant_stamp(
    db: AsyncSession, tenant_id: int | None, *, locked: bool
) -> tuple[object, ...] | None:
    plugin_query = select(Plugin.id, Plugin.updated_at, Plugin.enabled_at).where(
        Plugin.name == WECOM_PLUGIN_NAME, Plugin.is_deleted.is_(False)
    )
    if locked:
        plugin_query = plugin_query.with_for_update(of=Plugin, read=True)
    plugin = (await db.execute(plugin_query)).one_or_none()
    if plugin is None:
        return None

    gate = await evaluate_plugin_runtime_gate(
        db, WECOM_PLUGIN_NAME, tenant_id=tenant_id
    )
    if (
        not gate.allowed
        or gate.plugin_id != plugin.id
        or not WECOM_PROVIDER_CAPABILITIES.issubset(gate.granted_capabilities)
    ):
        return None
    if tenant_id is None and not ScopeChecker.is_visible_to_admin(
        gate.plugin_scope or ""
    ):
        return None

    stamp = tuple(plugin)
    if tenant_id is not None:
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
        stamp += tuple(grant)
        entitlement = await _tenant_plan_entitlement(db, tenant_id, locked=locked)
        if entitlement is None:
            return None
        stamp += entitlement
    return stamp


async def has_tenant_wecom_runtime_grant(db: AsyncSession, tenant_id: int) -> bool:
    """Check whether the tenant may use the provider before rendering its settings."""
    return await _wecom_grant_stamp(db, tenant_id, locked=False) is not None


async def _tenant_plan_entitlement(
    db: AsyncSession, tenant_id: int, *, locked: bool
) -> tuple[object, ...] | None:
    """Apply the same direct-action and parent-menu grants as tenant RBAC."""
    plan_query = (
        select(
            Tenant.plan_id,
            Tenant.updated_at,
            TenantPlan.updated_at,
        )
        .join(TenantPlan, TenantPlan.id == Tenant.plan_id)
        .where(
            Tenant.id == tenant_id,
            Tenant.is_active.is_(True),
            Tenant.is_deleted.is_(False),
            TenantPlan.is_active.is_(True),
            TenantPlan.is_deleted.is_(False),
        )
    )
    if locked:
        plan_query = plan_query.with_for_update(of=(Tenant, TenantPlan), read=True)
    plan = (await db.execute(plan_query)).one_or_none()
    if plan is None:
        return None

    # 中文: 使用实际授权关联的行代次区分删除后重授，并在兑换或投递时锁住授权。
    # EN: Version the granting link so regrants are distinct, and lock it during exchange or submission.
    granting_permission = aliased(Permission)
    links_query = (
        select(
            Permission.id,
            Permission.updated_at,
            granting_permission.id,
            granting_permission.updated_at,
            literal_column("tenant_plan_permissions.xmin::text"),
        )
        .select_from(Permission)
        .join(
            granting_permission,
            or_(
                granting_permission.id == Permission.id,
                and_(
                    granting_permission.id == Permission.parent_id,
                    granting_permission.type == "menu",
                ),
            ),
        )
        .join(
            tenant_plan_permissions,
            tenant_plan_permissions.c.permission_id == granting_permission.id,
        )
        .where(
            tenant_plan_permissions.c.plan_id == plan.plan_id,
            Permission.code.in_(_TENANT_CONFIG_CODES),
            Permission.type == "operation",
            Permission.is_enabled.is_(True),
            Permission.is_deleted.is_(False),
            Permission.scope.in_(("tenant", "both")),
            granting_permission.is_enabled.is_(True),
            granting_permission.is_deleted.is_(False),
            granting_permission.scope.in_(("tenant", "both")),
        )
        .order_by(Permission.id, granting_permission.id)
    )
    if locked:
        links_query = links_query.with_for_update(
            of=(Permission, granting_permission, tenant_plan_permissions), read=True
        )
    links = (await db.execute(links_query)).all()
    if not links:
        return None

    effective = await PermissionService(db)._get_tenant_plan_permissions(tenant_id)
    if effective is None or effective[0].isdisjoint(_TENANT_CONFIG_CODES):
        return None
    return (*plan, tuple(tuple(link) for link in links))


async def _verified_tenant_domain(
    db: AsyncSession, tenant_id: int, host: str, *, locked: bool
) -> tuple[object, ...] | None:
    if locked:
        # Keep the same lock order as the administrator login flow: grant,
        # tenant and plan, permission links, domain, then application. A domain lock alone does
        # not stop another transaction from disabling its tenant.
        tenant = (
            await db.execute(
                select(Tenant.id, Tenant.session_revocation_epoch)
                .where(
                    Tenant.id == tenant_id,
                    Tenant.is_active.is_(True),
                    Tenant.is_deleted.is_(False),
                )
                .with_for_update(of=Tenant, read=True)
            )
        ).one_or_none()
        if tenant is None:
            return None
        domain = (
            await db.execute(
                select(TenantDomain.id, TenantDomain.verified_at)
                .where(
                    TenantDomain.tenant_id == tenant_id,
                    func.lower(func.rtrim(TenantDomain.domain, ".")) == host,
                    TenantDomain.is_verified.is_(True),
                    TenantDomain.is_deleted.is_(False),
                )
                .with_for_update(of=TenantDomain, read=True)
            )
        ).one_or_none()
        return (*domain, tenant.session_revocation_epoch) if domain else None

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
    domain = (await db.execute(domain_query)).one_or_none()
    return tuple(domain) if domain is not None else None


def _wecom_bundle(
    side: str, tenant_id: int | None, host: str, stamp: tuple[object, ...]
) -> LoginProviderBundle:
    # 中文: 认证提供方在宿主中静态注册，插件清单不能指定可签发管理员会话的代码。
    # EN: Only the host registers this provider; a plugin manifest cannot select code for session issuance.
    return LoginProviderBundle(
        WECOM_PLUGIN_NAME,
        WeComLoginProvider(),
        side,
        tenant_id,
        host,
        hashlib.sha256(repr(stamp).encode()).hexdigest(),
    )


async def resolve_login_provider(
    db: AsyncSession,
    request: Request,
    side: str,
    *,
    locked: bool = False,
) -> LoginProviderBundle | None:
    tenant_id, host = request_login_scope(request, side)
    return await _resolve_scoped_provider(db, side, tenant_id, host, locked=locked)


async def resolve_domain_proof_provider(
    db: AsyncSession, request: Request
) -> LoginProviderBundle | None:
    """Resolve the host for a public verification-file read over HTTP or HTTPS."""
    if request.method not in {"GET", "HEAD"}:
        return None
    authority = parse_http_origin(
        f"{request.url.scheme}://{request.headers.get('host', '')}"
    )
    if (
        authority is None
        or ":" in authority.host
        or authority.port not in {None, 443 if authority.scheme == "https" else 80}
    ):
        return None
    if is_platform_host(authority.host):
        return await _resolve_scoped_provider(
            db, "admin", None, authority.host, locked=False
        )
    tenant = get_tenant_context(request)
    if not tenant or not tenant.is_resolved or tenant.tenant_id is None:
        return None
    return await _resolve_scoped_provider(
        db, "tenant", tenant.tenant_id, authority.host, locked=False
    )


async def lock_wecom_config_domain(
    db: AsyncSession, tenant_id: int | None, host: str
) -> bool:
    if tenant_id is None:
        return is_platform_host(host)
    if is_platform_host(host):
        return False
    return await _verified_tenant_domain(db, tenant_id, host, locked=True) is not None


async def _resolve_scoped_provider(
    db: AsyncSession, side: str, tenant_id: int | None, host: str, *, locked: bool
) -> LoginProviderBundle | None:
    stamp = await _wecom_grant_stamp(db, tenant_id, locked=locked)
    if stamp is None:
        return None
    if tenant_id is not None:
        domain = await _verified_tenant_domain(db, tenant_id, host, locked=locked)
        if domain is None:
            return None
        stamp += domain
    return _wecom_bundle(side, tenant_id, host, stamp)


async def resolve_tenant_wecom_application(
    db: AsyncSession, tenant_id: int
) -> tuple[LoginProviderBundle, RowMapping] | None:
    """在短事务内为受信服务读取企业应用。 / Resolve a tenant app for trusted services in a short transaction."""
    if type(tenant_id) is not int or tenant_id <= 0:
        return None
    stamp = await _wecom_grant_stamp(db, tenant_id, locked=True)
    if stamp is None:
        return None

    # Read only to select the domain. Re-read under the application row lock
    # after the tenant and domain locks, and reject any changed snapshot.
    config = await WeComLoginProvider.get_config(db, "tenant", tenant_id)
    if config is None or not (
        config["enabled"]
        and config["corp_id"]
        and config["agent_id"]
        and config["secret_ciphertext"]
    ):
        return None
    host = config["callback_host"]
    authority = parse_http_origin(f"https://{host}")
    if authority is None or authority.host != host or is_platform_host(host):
        return None
    domain = await _verified_tenant_domain(db, tenant_id, host, locked=True)
    if domain is None:
        return None
    current = await WeComLoginProvider.lock_config(db, "tenant", tenant_id)
    fields = (
        "id",
        "corp_id",
        "agent_id",
        "secret_ciphertext",
        "callback_host",
        "enabled",
        "revision",
    )
    if current is None or any(current[field] != config[field] for field in fields):
        return None
    return _wecom_bundle("tenant", tenant_id, host, stamp + domain), current


async def require_login_provider(db, request, side, *, locked=False):
    bundle = await resolve_login_provider(db, request, side, locked=locked)
    if bundle is None:
        raise HTTPException(404, _("common.not_found"))
    return bundle
