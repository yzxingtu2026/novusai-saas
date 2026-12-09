"""Bound new or changed organization grants by current direct parent grants."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.schema import Table

from app.core.i18n import _
from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.auth.permission import Permission

_ORGANIZATION_WRITE_LOCK_NAMESPACE = 0x4F524747


class OrgPermissionBoundary:
    def __init__(
        self,
        db: AsyncSession,
        node_table: Table,
        grant_table: Table,
        *,
        tenant_id: int | None = None,
    ) -> None:
        self.db = db
        self.node_table = node_table
        self.grant_table = grant_table
        self.tenant_id = tenant_id

    async def lock(self) -> None:
        # One transaction lock per organization tree serializes reads and writes.
        await self.db.execute(
            select(
                func.pg_advisory_xact_lock(
                    _ORGANIZATION_WRITE_LOCK_NAMESPACE,
                    self.tenant_id or 0,
                )
            )
        )

    async def direct_ids(self, node_id: int, *, enabled_only: bool = True) -> set[int]:
        query = (
            select(Permission.id)
            .select_from(
                self.grant_table.join(
                    self.node_table,
                    self.grant_table.c.org_node_id == self.node_table.c.id,
                ).join(
                    Permission,
                    self.grant_table.c.permission_id == Permission.id,
                )
            )
            .where(
                self.grant_table.c.org_node_id == node_id,
                self.node_table.c.is_deleted.is_(False),
            )
        )
        if self.tenant_id is not None:
            query = query.where(self.node_table.c.tenant_id == self.tenant_id)
        if enabled_only:
            query = query.where(
                Permission.is_enabled.is_(True), Permission.is_deleted.is_(False)
            )
        result = await self.db.execute(query)
        return set(result.scalars().all())

    async def require_new_grants(
        self, parent_id: int | None, permission_ids: Iterable[int]
    ) -> None:
        if parent_id is None:
            return
        new_ids = set(permission_ids)
        if not new_ids:
            return
        outside = new_ids - await self.direct_ids(parent_id)
        if outside:
            raise BusinessException(
                message=_("role.new_permission_outside_parent"),
                code=ErrorCode.FORBIDDEN,
                data={"forbidden_permission_ids": sorted(outside)},
            )
