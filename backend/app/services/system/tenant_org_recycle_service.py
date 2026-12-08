"""Platform view of tenant organization records in the global recycle bin."""

from __future__ import annotations

from sqlalchemy import select

from app.core.base_repository import BaseRepository
from app.core.base_service import GlobalService
from app.enums.common import RecycleStageEnum
from app.models.org.tenant_org_node import TenantOrgNode
from app.services.tenant.tenant_org_node_service import TenantOrgNodeService


class AdminTenantOrgRecycleRepository(BaseRepository[TenantOrgNode]):
    model = TenantOrgNode


class AdminTenantOrgRecycleService(
    GlobalService[TenantOrgNode, AdminTenantOrgRecycleRepository]
):
    """Read across tenants; mutate through the owning tenant's tree service."""

    model = TenantOrgNode
    repository_class = AdminTenantOrgRecycleRepository

    async def _owner_service(self, item_id: int) -> TenantOrgNodeService | None:
        row = await self.db.execute(
            select(TenantOrgNode.tenant_id).where(
                TenantOrgNode.id == item_id,
                TenantOrgNode.is_deleted.is_(True),
                TenantOrgNode.recycle_stage == RecycleStageEnum.GLOBAL.value,
            )
        )
        tenant_id = row.scalar_one_or_none()
        return (
            TenantOrgNodeService(self.db, tenant_id) if tenant_id is not None else None
        )

    async def restore(
        self,
        id: int,
        recycle_stage: str | None = None,
        delete_level: str | None = None,
    ) -> TenantOrgNode | None:
        service = await self._owner_service(id)
        if service is None:
            return None
        return await service.restore(
            id, recycle_stage=recycle_stage, delete_level=delete_level
        )

    async def permanent_delete(self, id: int, delete_level: str | None = None) -> bool:
        service = await self._owner_service(id)
        if service is None:
            return False
        return await service.permanent_delete(id, delete_level=delete_level)
