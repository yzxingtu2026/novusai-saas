"""Grant authority checked inside the same transaction as tenant role writes."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.i18n import _
from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.auth.tenant_admin_role import TenantAdminRole
from app.models.org.tenant_org_node import TenantOrgNode
from app.models.tenant.tenant_admin import TenantAdmin


class GrantAuthorityService:
    def __init__(self, db: AsyncSession, tenant_id: int):
        self.db = db
        self.tenant_id = tenant_id

    async def _actor_permissions(self, actor_id: int) -> set[int]:
        from app.rbac.services.permission_service import PermissionService

        result = await self.db.execute(
            select(TenantAdmin)
            .where(
                TenantAdmin.id == actor_id,
                TenantAdmin.tenant_id == self.tenant_id,
                TenantAdmin.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        actor = result.scalar_one_or_none()
        if actor is None or not actor.is_active:
            self._deny()
        if actor.role_id is not None:
            await self.db.execute(
                select(TenantAdminRole.id)
                .where(
                    TenantAdminRole.id == actor.role_id,
                    TenantAdminRole.tenant_id == self.tenant_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        if actor.org_node_id is not None:
            await self.db.execute(
                select(TenantOrgNode.id)
                .where(
                    TenantOrgNode.id == actor.org_node_id,
                    TenantOrgNode.tenant_id == self.tenant_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        return await PermissionService(
            self.db
        ).get_tenant_admin_effective_permission_ids(actor)

    @staticmethod
    def _deny() -> None:
        raise BusinessException(
            message=_("rbac.permission_denied"), code=ErrorCode.FORBIDDEN
        )

    async def require_permissions(
        self, actor_id: int, permission_ids: list[int]
    ) -> None:
        allowed = await self._actor_permissions(actor_id)
        if not set(permission_ids) <= allowed:
            self._deny()

    async def require_position(
        self, actor_id: int, *, org_node_id: int | None, role_id: int | None
    ) -> None:
        allowed = await self._actor_permissions(actor_id)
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
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            node = result.scalar_one_or_none()
            if node is None:
                self._deny()
            granted.update(
                p.id for p in node.permissions if p.is_enabled and not p.is_deleted
            )
        if role_id is not None:
            result = await self.db.execute(
                select(TenantAdminRole)
                .options(selectinload(TenantAdminRole.permissions))
                .where(
                    TenantAdminRole.id == role_id,
                    TenantAdminRole.tenant_id == self.tenant_id,
                    TenantAdminRole.is_deleted.is_(False),
                    TenantAdminRole.is_active.is_(True),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            role = result.scalar_one_or_none()
            if role is None:
                self._deny()
            granted.update(
                p.id for p in role.permissions if p.is_enabled and not p.is_deleted
            )
        if not granted <= allowed:
            self._deny()
