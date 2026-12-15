"""Server-owned direct upload leases shared by ordinary and protected uploads."""

import hashlib
import json
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_model import utc_now
from app.core.i18n import _
from app.exceptions import BusinessException, StorageConfigError, StorageError
from app.models.tenant.attachment import Attachment
from app.models.tenant.direct_upload import DirectUpload
from app.services.common.storage_config_resolver import StorageConfigResolver
from app.storage import StorageConfig, storage_manager

TTL = 600


def invalid_upload() -> BusinessException:
    return BusinessException(
        message=_("error.common.invalid_parameter"),
        data={"reason": "invalid_direct_upload"},
    )


def storage_identity(config: StorageConfig) -> str:
    if config.driver != "qiniu-kodo":
        raise StorageConfigError()
    opts = config.options or {}
    # Bind account, object namespace, visibility and origin. Never persist credentials.
    values = [
        config.driver,
        opts.get("bucket") or config.root_path,
        opts.get("prefix", "").strip("/"),
        config.base_url,
        opts.get("is_private"),
        opts.get("access_key"),
    ]
    return hashlib.sha256(
        json.dumps(values, separators=(",", ":")).encode()
    ).hexdigest()


class DirectUploadService:
    """Caller owns the transaction. No object path, actor or metadata from completion JSON."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def issue(
        self,
        *,
        tenant_id: int,
        actor: str,
        purpose: str,
        config: StorageConfig,
        path: str,
        size: int,
        mime_type: str,
        metadata: dict,
    ) -> dict:
        identity = storage_identity(config)
        if (
            not actor
            or not purpose
            or type(size) is not int
            or size <= 0
            or len(path) > 512
            or len(mime_type) > 128
        ):
            raise invalid_upload()
        now = utc_now()
        pending = await self.db.scalar(
            select(func.count())
            .select_from(DirectUpload)
            .where(
                DirectUpload.tenant_id == tenant_id,
                DirectUpload.actor == actor,
                DirectUpload.attachment_id.is_(None),
                DirectUpload.expires_at > now,
            )
        )
        if pending >= 64:
            raise invalid_upload()
        # Reject accidental path reuse before any ticket can be issued.
        if (
            await self.db.scalar(
                select(Attachment.id).where(Attachment.path == path).limit(1)
            )
            is not None
        ):
            raise invalid_upload()
        driver = storage_manager.get_driver(config)
        form = await driver.create_direct_upload_form(
            path, size=size, mime_type=mime_type, expires_in=TTL
        )
        now = utc_now()
        record = DirectUpload(
            upload_id=uuid.uuid4().hex,
            tenant_id=tenant_id,
            actor=actor,
            purpose=purpose,
            path=path,
            config_hash=identity,
            size=size,
            mime_type=mime_type,
            payload=metadata,
            expires_at=now + timedelta(seconds=TTL),
            # Never delete a key while the insertion token might still be valid.
            sweep_at=now + timedelta(seconds=TTL + 600),
        )
        self.db.add(record)
        await self.db.flush()
        return {**form, "upload_id": record.upload_id}

    async def _lock(
        self,
        *,
        upload_id: str,
        tenant_id: int,
        actor: str,
        purpose: str,
        config: StorageConfig,
    ) -> DirectUpload:
        record = await self.db.scalar(
            select(DirectUpload)
            .where(
                DirectUpload.upload_id == upload_id,
                DirectUpload.tenant_id == tenant_id,
                DirectUpload.actor == actor,
                DirectUpload.purpose == purpose,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if record is None or record.config_hash != storage_identity(config):
            raise invalid_upload()
        return record

    async def claim(
        self,
        *,
        upload_id: str,
        tenant_id: int,
        actor: str,
        purpose: str,
        config: StorageConfig,
    ) -> DirectUpload:
        record = await self._lock(
            upload_id=upload_id,
            tenant_id=tenant_id,
            actor=actor,
            purpose=purpose,
            config=config,
        )
        if record.aborted:
            raise invalid_upload()
        if record.attachment_id is not None:
            return record
        if record.expires_at <= utc_now():
            raise invalid_upload()
        driver = storage_manager.get_driver(config)
        size, mime, _etag = await driver.inspect_direct_upload(record.path)
        if (
            size != record.size
            or mime.split(";")[0].strip().lower() != record.mime_type
            or record.purpose == "ordinary"
            and _etag != record.payload.get("etag")
        ):
            raise invalid_upload()
        return record

    async def finish(self, record: DirectUpload, attachment_id: int) -> None:
        # This check also prevents sweeping an object on a failed business transaction.
        if record.aborted or record.attachment_id not in (None, attachment_id):
            raise invalid_upload()
        await self.db.flush()
        bound = await self.db.scalar(
            select(Attachment.id).where(
                Attachment.id == attachment_id,
                Attachment.path == record.path,
                Attachment.tenant_id == record.tenant_id,
                Attachment.driver == "qiniu-kodo",
            )
        )
        if bound is None:
            raise invalid_upload()
        record.attachment_id = attachment_id
        record.sweep_at = utc_now() + timedelta(hours=24)
        await self.db.flush()

    async def abort(
        self,
        *,
        upload_id: str,
        tenant_id: int,
        actor: str,
        purpose: str,
        config: StorageConfig,
    ) -> None:
        record = await self._lock(
            upload_id=upload_id,
            tenant_id=tenant_id,
            actor=actor,
            purpose=purpose,
            config=config,
        )
        if record.attachment_id is None:
            record.aborted = True
            await self.db.flush()

    async def reap_one(self) -> str | None:
        row = await self.db.scalar(
            select(DirectUpload)
            .where(DirectUpload.sweep_at <= utc_now())
            .order_by(DirectUpload.sweep_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        if row.attachment_id is None:
            attached = await self.db.scalar(
                select(Attachment.id).where(Attachment.path == row.path).limit(1)
            )
            if attached is None:
                resolver = StorageConfigResolver(self.db)
                try:
                    if row.tenant_id == 0 or row.actor.startswith("platform_admin:"):
                        config = await resolver.resolve_platform_config()
                    else:
                        _, config, _quota = await resolver.resolve_context(
                            row.tenant_id
                        )
                    if storage_identity(config) != row.config_hash:
                        raise StorageConfigError()
                    driver = storage_manager.get_driver(config)
                    if not await driver.delete(row.path) and await driver.exists(
                        row.path
                    ):
                        raise StorageError()
                except Exception:
                    # Provider failures or config changes never justify trying another bucket.
                    row.sweep_at = utc_now() + timedelta(hours=1)
                    return "deferred"
        await self.db.delete(row)
        return "settled"
