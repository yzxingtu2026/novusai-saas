"""
附件仓储 / Attachment Repository

提供附件数据访问能力（企业隔离）
Provides attachment data access (tenant-isolated).
"""

from sqlalchemy import func, select

from app.core.base_repository import TenantRepository
from app.enums.attachment import AttachmentSource
from app.models.tenant.attachment import Attachment


class AttachmentRepository(TenantRepository[Attachment]):
    """
    附件仓储 / Attachment repository (tenant-scoped).
    """

    model = Attachment

    _scope_fields = {
        "tenant": {
            "id",
            "tenant_id",
            "name",
            "original_name",
            "path",
            "hash",
            "mime_type",
            "extension",
            "visibility",
            "status",
            "driver",
            "source",
            "business_type",
            "created_at",
            "updated_at",
        },
        "admin": {
            "id",
            "tenant_id",
            "name",
            "original_name",
            "path",
            "hash",
            "mime_type",
            "extension",
            "visibility",
            "status",
            "driver",
            "source",
            "uploader_id",
            "business_type",
            "business_id",
            "created_at",
            "updated_at",
        },
    }

    async def get_by_hash(
        self,
        file_hash: str,
        driver: str | None = None,
        visibility: str | None = None,
        *,
        tenant_user_id: int | None = None,
    ) -> Attachment | None:
        """
        根据哈希获取附件 / Get attachment by hash.

        Args:
            file_hash: 文件哈希
            driver: 存储驱动名称，传入时仅匹配同驱动的记录（防止驱动切换后误命中）
            visibility: 附件可见性，传入时仅匹配同可见性的记录（防止 public/private 误复用）
            tenant_user_id: 仅复用此用户上传的附件 / Reuse only uploads owned by this user
        """
        query = select(self.model).where(
            self.model.tenant_id == self.tenant_id,
            self.model.hash == file_hash,
            self.model.is_deleted.is_(False),
            self.model.status == "active",
        )
        if driver is not None:
            query = query.where(self.model.driver == driver)
        if visibility is not None:
            query = query.where(self.model.visibility == visibility)
        if tenant_user_id is not None:
            query = query.where(
                self.model.source == AttachmentSource.TENANT_USER.value,
                self.model.uploader_id == tenant_user_id,
            )
        result = await self.db.execute(query.order_by(self.model.id.desc()).limit(1))
        return result.scalar_one_or_none()

    async def get_by_path(self, path: str) -> Attachment | None:
        """
        根据存储路径获取附件 / Get attachment by storage path.
        """
        result = await self.db.execute(
            select(self.model).where(
                self.model.tenant_id == self.tenant_id,
                self.model.path == path,
                self.model.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def sum_size(self) -> int:
        """
        统计企业附件总占用大小 / Sum tenant attachment total size.
        """
        result = await self.db.execute(
            select(func.coalesce(func.sum(self.model.size), 0)).where(
                self.model.tenant_id == self.tenant_id,
                self.model.is_deleted.is_(False),
            )
        )
        return int(result.scalar() or 0)


__all__ = ["AttachmentRepository"]
