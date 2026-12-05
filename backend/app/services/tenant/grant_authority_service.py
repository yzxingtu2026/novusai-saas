"""Check tenant role grants in the transaction that changes them."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.i18n import _
from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.auth.tenant_admin_role import TenantAdminRole
from app.models.org.tenant_org_node import TenantOrgNode
from app.models.tenant.tenant import Tenant
from app.models.tenant.tenant_admin import TenantAdmin

ROLE_GRANT_PERMISSION = "permission_role:assign_permissions"


class GrantAuthorityService:
    def __init__(self, db: AsyncSession, tenant_id: int):
        self.db = db
        self.tenant_id = tenant_id

    async def lock_tenant_writes(self) -> None:
        # Serialize grant mutations before taking employee, role or node locks.
        result = await self.db.execute(
            select(Tenant.id)
            .where(Tenant.id == self.tenant_id, Tenant.is_deleted.is_(False))
            .with_for_update(key_share=True)
        )
        if result.scalar_one_or_none() is None:
            self._deny()

    async def _actor(self, actor_id: int) -> TenantAdmin:
        result = await self.db.execute(
            select(TenantAdmin)
            .where(
                TenantAdmin.id == actor_id,
                TenantAdmin.tenant_id == self.tenant_id,
                TenantAdmin.is_deleted.is_(False),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        actor = result.scalar_one_or_none()
        if actor is None or not actor.is_active:
            self._deny()
        for model, identifier in (
            (TenantAdminRole, actor.role_id),
            (TenantOrgNode, actor.org_node_id),
        ):
            if identifier is not None:
                await self.db.execute(
                    select(model.id)
                    .where(model.id == identifier, model.tenant_id == self.tenant_id)
                    .with_for_update(key_share=True)
                )
        return actor

    @staticmethod
    def _deny() -> None:
        raise BusinessException(
            message=_("rbac.permission_denied"), code=ErrorCode.FORBIDDEN
        )

    async def _require_grants(
        self, actor: TenantAdmin, granted: set[int], *, require_role_grant: bool
    ) -> None:
        from app.rbac.services.permission_service import PermissionService

        permission_service = PermissionService(self.db)
        if require_role_grant:
            codes = await permission_service.get_tenant_admin_permissions(actor)
            if not permission_service.check_permission(codes, ROLE_GRANT_PERMISSION):
                self._deny()
        allowed = await permission_service.get_tenant_admin_effective_permission_ids(
            actor
        )
        if not granted <= allowed:
            self._deny()

    async def require_permissions(
        self, actor_id: int, permission_ids: Iterable[int]
    ) -> None:
        actor = await self._actor(actor_id)
        await self._require_grants(actor, set(permission_ids), require_role_grant=True)

    async def require_node_permissions(
        self, actor_id: int, node_id: int | None, permission_ids: Iterable[int]
    ) -> None:
        from app.services.tenant.tenant_org_authority_service import (
            TenantOrgAuthorityService,
        )

        actor = await self._actor(actor_id)
        authority = TenantOrgAuthorityService(self.db, actor)
        if not await authority.can_assign_permissions_for_node(node_id):
            self._deny()
        await self._require_grants(actor, set(permission_ids), require_role_grant=False)

    async def require_position(
        self,
        actor_id: int,
        *,
        org_node_id: int | None,
        role_id: int | None,
        prior_role_id: int | None = None,
    ) -> None:
        actor = await self._actor(actor_id)
        granted: set[int] = set()
        if org_node_id is not None:
            result = await self.db.execute(
                select(TenantOrgNode)
                .options(selectinload(TenantOrgNode.permissions))
                .where(
                    TenantOrgNode.id == org_node_id,
                    TenantOrgNode.tenant_id == self.tenant_id,
                    TenantOrgNode.is_deleted.is_(False),
                    TenantOrgNode.is_active.is_(True),
                )
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
            node = result.scalar_one_or_none()
            if node is None:
                self._deny()
            granted.update(
                p.id for p in node.permissions if p.is_enabled and not p.is_deleted
            )

        role_ids = {item for item in (role_id, prior_role_id) if item is not None}
        if role_ids:
            result = await self.db.execute(
                select(TenantAdminRole)
                .options(selectinload(TenantAdminRole.permissions))
                .where(
                    TenantAdminRole.id.in_(role_ids),
                    TenantAdminRole.tenant_id == self.tenant_id,
                    TenantAdminRole.is_deleted.is_(False),
                )
                .order_by(TenantAdminRole.id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
            roles = {role.id: role for role in result.scalars()}
            if role_id is not None and (
                role_id not in roles or not roles[role_id].is_active
            ):
                self._deny()
            for role in roles.values():
                granted.update(
                    p.id for p in role.permissions if p.is_enabled and not p.is_deleted
                )

        if granted or role_ids:
            await self._require_grants(actor, granted, require_role_grant=True)
