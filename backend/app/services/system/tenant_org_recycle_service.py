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

    async def get_global_deleted_owner(self, item_id: int) -> int | None:
        row = await self.db.execute(
            select(self.model.tenant_id).where(
                self.model.id == item_id,
                self.model.is_deleted.is_(True),
                self.model.recycle_stage == RecycleStageEnum.GLOBAL.value,
            )
        )
        return row.scalar_one_or_none()


class AdminTenantOrgRecycleService(
    GlobalService[TenantOrgNode, AdminTenantOrgRecycleRepository]
):
    """Read across tenants; mutate through the owning tenant's tree service."""

    model = TenantOrgNode
    repository_class = AdminTenantOrgRecycleRepository

    async def _owner_service(self, item_id: int) -> TenantOrgNodeService | None:
        tenant_id = await self.repo.get_global_deleted_owner(item_id)
        return (
            TenantOrgNodeService(self.db, tenant_id) if tenant_id is not None else None
        )

    async def restore(
        self,
        id: int,
        recycle_stage: str | None = None,
        delete_level: str | None = None,
    ) -> TenantOrgNode | None:
        if recycle_stage not in (None, RecycleStageEnum.GLOBAL.value):
            return None
        service = await self._owner_service(id)
        if service is None:
            return None
        return await service.restore(
            id, recycle_stage=RecycleStageEnum.GLOBAL.value, delete_level=delete_level
        )

    async def permanent_delete(self, id: int, delete_level: str | None = None) -> bool:
        service = await self._owner_service(id)
        if service is None:
            return False
        return await service.permanent_delete(id, delete_level=delete_level)
