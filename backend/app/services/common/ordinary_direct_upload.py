"""Ordinary browser uploads. The app exchanges metadata, not the body of the object."""

from sqlalchemy import select

from app.configs.service import ConfigService
from app.enums.attachment import (
    AttachmentSource,
    AttachmentStatus,
    AttachmentVisibility,
)
from app.models.tenant.attachment import Attachment
from app.models.tenant.direct_upload import DirectUpload
from app.models.tenant.tenant import Tenant
from app.schemas.tenant.direct_upload import DirectFile, DirectInit
from app.services.common.attachment_direct_upload import (
    DirectUploadService,
    invalid_upload,
)
from app.services.common.attachment_integrity import verify_reusable_attachment
from app.services.common.file_validator import FileValidator, validate_result_or_raise
from app.services.common.storage_config_resolver import resolve_upload_visibility
from app.services.system.attachment_service import AdminAttachmentService
from app.services.tenant.attachment_service import AttachmentService
from app.storage.base import UploadResult


class OrdinaryDirectUpload:
    def __init__(
        self,
        db,
        *,
        tenant_id: int,
        source: AttachmentSource,
        uploader_id: int | None,
        actor: str | None = None,
    ):
        self.db = db
        self.tenant_id = tenant_id
        self.uploader_id = uploader_id
        self.source = source
        self.actor = actor or f"{source.value}:{uploader_id}"
        self.platform = source == AttachmentSource.PLATFORM_ADMIN
        self.service = (
            AdminAttachmentService(db)
            if self.platform
            else AttachmentService(db, tenant_id)
        )
        self.leases = DirectUploadService(db)

    async def context(self):
        if self.platform:
            return "platform", await self.service._resolve_platform_storage_config()
        await self.service._ensure_upload_enabled()
        mode, config, _apply = await self.service._resolve_storage_context()
        return mode, config

    async def validate(self, body: DirectFile) -> None:
        validator = FileValidator(self.db)
        if self.platform:
            result = await validator.validate_for_platform(body.filename, body.size)
        else:
            result = await validator.validate_for_tenant(
                self.tenant_id, body.filename, body.size
            )
        validate_result_or_raise(result)

    async def _admit(self, size: int, *, reserve: bool) -> None:
        # Different leases must serialize against a common tenant before sizing.
        # The outer attachment transaction commits both the decision and its row.
        owner = await self.db.scalar(
            select(Tenant.id)
            .where(Tenant.id == self.tenant_id, Tenant.is_deleted.is_(False))
            .with_for_update()
        )
        if owner is None:
            raise invalid_upload()
        await self.service._check_quota(size, reserve_direct=reserve)

    async def issue_file(
        self, body: DirectFile, *, mode, config, purpose, extra
    ) -> dict:
        await self.validate(body)
        if not self.platform:
            await self._admit(body.size, reserve=True)
        path = (
            self.service._build_storage_path(self.tenant_id, body.filename)
            if self.platform
            else self.service._build_storage_path(body.filename, mode)
        )
        return await self.leases.issue(
            tenant_id=self.tenant_id,
            actor=self.actor,
            purpose=purpose,
            config=config,
            path=path,
            size=body.size,
            mime_type=body.mime_type,
            metadata={
                "filename": body.filename,
                "etag": body.etag,
                "mode": mode,
                **extra,
            },
        )

    async def init(self, body: DirectInit) -> dict:
        if not self.platform and body.tenant_id is not None:
            raise invalid_upload()
        if self.source == AttachmentSource.TENANT_USER and (
            body.business_type is not None or body.business_id is not None
        ):
            raise invalid_upload()

        mode, config = await self.context()
        if config.driver != "qiniu-kodo":
            return {"supported": False}
        requested = (
            body.visibility
            or await ConfigService(self.db).get_platform_config(
                "platform_storage_default_visibility", default="private"
            )
            or "private"
        )
        visibility = resolve_upload_visibility(config, AttachmentVisibility(requested))
        await self.validate(body)
        # Existing SHA-256 preflights still work for historical objects. For new
        # objects only the provider's authenticated content fingerprint is trusted.
        digest = "qetag:" + body.etag
        if self.platform:
            existing = await self.service.repo.get_by_hash(
                digest,
                driver=config.driver,
                visibility=visibility.value,
                tenant_id=self.tenant_id,
            )
        else:
            existing = await self.service._find_reusable_attachment(
                digest,
                driver=config.driver,
                visibility=visibility,
                source=self.source,
                uploader_id=self.uploader_id,
            )
        if existing and await verify_reusable_attachment(
            self.db,
            existing,
            file_hash=digest,
            size=body.size,
            storage_config=config,
            storage_scope="platform" if mode == "platform" else "tenant",
        ):
            return {"reused": await self.result(existing)}
        return await self.issue_file(
            body,
            mode=mode,
            config=config,
            purpose="ordinary",
            extra={
                "business_type": body.business_type,
                "business_id": body.business_id,
                "visibility": visibility.value,
            },
        )

    async def result(self, attachment):
        return {
            "attachment": attachment,
            "url": self.service._build_client_access_url(attachment),
            "used_bytes": 0 if self.platform else await self.service.repo.sum_size(),
        }

    async def persist(
        self,
        record: DirectUpload,
        *,
        mode,
        config,
        business_type: str | None,
        business_id: int | None,
        visibility: AttachmentVisibility,
    ):
        if record.payload["mode"] != mode or record.attachment_id is not None:
            raise invalid_upload()
        file = DirectFile(
            filename=record.payload["filename"],
            size=record.size,
            mime_type=record.mime_type,
            etag=record.payload["etag"],
        )
        await self.validate(file)
        if not self.platform:
            await self._admit(record.size, reserve=False)
        uploaded = UploadResult(
            path=record.path,
            url="",
            size=record.size,
            hash="qetag:" + file.etag,
            mime_type=record.mime_type,
            driver=config.driver,
        )
        row = await self.service._create_attachment(
            **({"tenant_id": self.tenant_id} if self.platform else {}),
            filename=file.filename,
            storage_path=record.path,
            upload_result=uploaded,
            visibility=visibility,
            source=self.source,
            uploader_id=self.uploader_id,
            business_type=business_type,
            business_id=business_id,
            metadata=None,
            storage_config=config,
            storage_scope="platform" if mode == "platform" else "tenant",
        )
        await self.leases.finish(record, row.id)
        return row

    async def settle(self, upload_id: str, *, abort: bool) -> dict:
        if self.platform:
            owner = await self.db.scalar(
                select(DirectUpload.tenant_id).where(
                    DirectUpload.upload_id == upload_id,
                    DirectUpload.actor == self.actor,
                    DirectUpload.purpose == "ordinary",
                )
            )
            if owner is None:
                raise invalid_upload()
            self.tenant_id = owner
        mode, config = await self.context()
        args = {
            "upload_id": upload_id,
            "tenant_id": self.tenant_id,
            "actor": self.actor,
            "purpose": "ordinary",
            "config": config,
        }
        if abort:
            await self.leases.abort(**args)
            return {"cancelled": True}
        record = await self.leases.claim(**args)
        if record.attachment_id is not None:
            row = await self.db.scalar(
                select(Attachment).where(
                    Attachment.id == record.attachment_id,
                    Attachment.path == record.path,
                    Attachment.tenant_id == self.tenant_id,
                    Attachment.uploader_id == self.uploader_id,
                    Attachment.source == self.source.value,
                    Attachment.is_deleted.is_(False),
                    Attachment.status == AttachmentStatus.ACTIVE.value,
                )
            )
            if row is None:
                raise invalid_upload()
        else:
            row = await self.persist(
                record,
                mode=mode,
                config=config,
                business_type=record.payload["business_type"],
                business_id=record.payload["business_id"],
                visibility=AttachmentVisibility(record.payload["visibility"]),
            )
        return await self.result(row)
