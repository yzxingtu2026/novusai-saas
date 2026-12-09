"""Direct organization grants must remain inside the immediate parent's grants."""

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import _
from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.auth.permission import Permission


class OrgPermissionBoundary:
    def __init__(self, db: AsyncSession, node_model, grant_table, tenant_id: int = 0):
        self.db = db
        self.node_model = node_model
        self.grant_table = grant_table
        self.tenant_id = tenant_id

    async def lock(self) -> None:
        # One transaction lock per organization tree serializes reads and writes.
        await self.db.execute(
            select(func.pg_advisory_xact_lock(202000000 + self.tenant_id))
        )

    async def direct_ids(self, node_id: int) -> set[int]:
        result = await self.db.execute(
            select(Permission.id)
            .select_from(self.grant_table.join(Permission))
            .where(
                self.grant_table.c.org_node_id == node_id,
                Permission.is_enabled.is_(True),
                Permission.is_deleted.is_(False),
            )
        )
        return set(result.scalars().all())

    async def validate(self, parent_id: int | None, permission_ids: list[int]) -> None:
        if parent_id is None:
            return
        outside = set(permission_ids) - await self.direct_ids(parent_id)
        if outside:
            raise BusinessException(
                message=_("role.permission_outside_parent"),
                code=ErrorCode.FORBIDDEN,
                data={"forbidden_permission_ids": sorted(outside)},
            )

    async def converge(self, node_id: int, parent_id: int | None) -> None:
        if parent_id is None:
            return
        allowed = await self.direct_ids(parent_id)
        query = delete(self.grant_table).where(
            self.grant_table.c.org_node_id == node_id
        )
        if allowed:
            query = query.where(self.grant_table.c.permission_id.not_in(allowed))
        await self.db.execute(query)

    async def converge_descendants(self, descendants) -> None:
        # Repository returns ancestors before descendants, so each edge uses the
        # already narrowed direct grants of its immediate parent.
        for node in descendants:
            await self.converge(node.id, node.parent_id)
