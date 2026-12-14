"""Short lived, provider backed attachment upload tickets."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any

import anyio

from app.core.i18n import _
from app.enums import ErrorCode
from app.enums.attachment import AttachmentSource, AttachmentVisibility
from app.exceptions import BusinessException, StorageError
from app.services.common.attachment_integrity import verify_reusable_attachment
from app.services.common.attachment_upload_transaction import (
    current_upload_transaction,
    remove_chunk_session_after_commit,
)
from app.services.common.storage_config_resolver import resolve_upload_visibility
from app.services.system.attachment_service import AdminAttachmentService
from app.services.tenant.attachment_service import AttachmentService
from app.storage import StorageConfig, StorageVisibility, UploadResult, storage_manager

_ROOT = Path(tempfile.gettempdir()) / "novusai_direct_uploads"
_TTL = 600


def _ticket_path(upload_id: str) -> Path:
    allowed = "-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if not upload_id or len(upload_id) > 96 or any(c not in allowed for c in upload_id):
        raise BusinessException(
            message=_("error.common.not_found"), code=ErrorCode.NOT_FOUND
        )
    return _ROOT / f"{upload_id}.json"


def _config_fingerprint(config: StorageConfig) -> str:
    payload = json.dumps(
        {
            "driver": config.driver,
            "root_path": config.root_path,
            "base_url": config.base_url,
            "options": config.options,
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


async def _write_ticket(ticket: dict[str, Any]) -> None:
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _ticket_path(ticket["upload_id"])

    def write() -> None:
        with open(path, "x", encoding="utf-8") as stream:
            os.chmod(path, 0o600)
            json.dump(ticket, stream, ensure_ascii=False)

    await anyio.to_thread.run_sync(write)


async def _read_ticket(upload_id: str) -> dict[str, Any]:
    path = _ticket_path(upload_id)
    if not path.exists():
        raise BusinessException(
            message=_("error.common.not_found"), code=ErrorCode.NOT_FOUND
        )

    def read() -> dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BusinessException(
                message=_("error.common.not_found"), code=ErrorCode.NOT_FOUND
            ) from exc

    return await anyio.to_thread.run_sync(read)


async def _remove_ticket(upload_id: str) -> None:
    await anyio.to_thread.run_sync(
        lambda: _ticket_path(upload_id).unlink(missing_ok=True)
    )


async def _update_ticket(upload_id: str, updates: dict[str, Any]) -> None:
    path = _ticket_path(upload_id)

    def update() -> None:
        ticket = json.loads(path.read_text(encoding="utf-8"))
        ticket.update(updates)
        path.write_text(json.dumps(ticket, ensure_ascii=False), encoding="utf-8")

    await anyio.to_thread.run_sync(update)


class DirectUploadService:
    """Coordinate authorization, object verification, and attachment persistence."""

    def __init__(
        self,
        db,
        *,
        tenant_id: int,
        actor_id: int,
        platform: bool,
        source: AttachmentSource,
    ) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.actor_id = actor_id
        self.platform = platform
        self.source = source
        self.service = (
            AdminAttachmentService(db) if platform else AttachmentService(db, tenant_id)
        )

    async def _context(
        self, filename: str, size: int, visibility: AttachmentVisibility
    ):
        if self.platform:
            validate = await self.service._file_validator.validate_for_platform(
                filename, size
            )
            from app.services.common.file_validator import validate_result_or_raise

            validate_result_or_raise(validate)
            config = await self.service._resolve_platform_storage_config()
            mode = "platform"
        else:
            await self.service._ensure_upload_enabled()
            validate = await self.service._file_validator.validate_for_tenant(
                self.tenant_id, filename, size
            )
            from app.services.common.file_validator import validate_result_or_raise

            validate_result_or_raise(validate)
            mode, config, _ = await self.service._resolve_storage_context()
            await self.service._check_quota(size)
        effective = resolve_upload_visibility(config, visibility)
        if config.driver != "qiniu-kodo":
            raise StorageError(
                status_code=422, data={"reason": "direct_upload_unsupported"}
            )
        return mode, config, effective

    async def init(
        self,
        *,
        filename: str,
        size: int,
        mime_type: str | None,
        digest: str | None,
        visibility: AttachmentVisibility,
        business_type: str | None,
        business_id: int | None,
        complete_url: str,
        abort_url: str,
    ) -> dict[str, Any]:
        mode, config, effective = await self._context(filename, size, visibility)
        path = (
            self.service._build_storage_path(self.tenant_id, filename)
            if self.platform
            else self.service._build_storage_path(filename, mode)
        )
        driver = storage_manager.get_driver(config)
        upload_id = secrets.token_urlsafe(32)
        metadata = {"sha256": digest} if digest else {}
        form = await driver.create_direct_upload_form(
            path, size=size, mime_type=mime_type, expires_in=_TTL, metadata=metadata
        )
        ticket = {
            "upload_id": upload_id,
            "tenant_id": self.tenant_id,
            "actor_id": self.actor_id,
            "platform": self.platform,
            "source": self.source.value,
            "filename": filename,
            "size": size,
            "mime_type": mime_type,
            "digest": digest,
            "visibility": effective.value,
            "business_type": business_type,
            "business_id": business_id,
            "path": path,
            "driver": config.driver,
            "config_fingerprint": _config_fingerprint(config),
            "created_at": anyio.current_time(),
            "expires_at": anyio.current_time() + _TTL,
        }
        await _write_ticket(ticket)
        return {
            "upload_id": upload_id,
            **form,
            "complete_url": complete_url,
            "abort_url": abort_url,
        }

    async def _authorized_ticket(
        self, upload_id: str, *, allow_expired: bool = False
    ) -> tuple[dict[str, Any], StorageConfig, Any]:
        ticket = await _read_ticket(upload_id)
        if (
            bool(ticket.get("platform")) != self.platform
            or int(ticket.get("tenant_id", -1)) != self.tenant_id
            or int(ticket.get("actor_id", -1)) != self.actor_id
        ):
            raise BusinessException(
                message=_("error.common.not_found"), code=ErrorCode.NOT_FOUND
            )
        if (
            not allow_expired
            and float(ticket.get("expires_at", 0)) < anyio.current_time()
        ):
            raise StorageError(
                status_code=410, data={"reason": "direct_upload_expired"}
            )
        if self.platform:
            config = await self.service._resolve_platform_storage_config()
        else:
            _mode, config, _quota = await self.service._resolve_storage_context()
        if _config_fingerprint(config) != ticket.get("config_fingerprint"):
            raise StorageError(
                status_code=409, data={"reason": "direct_upload_config_changed"}
            )
        driver = storage_manager.get_driver(config)
        return ticket, config, driver

    async def complete(self, upload_id: str) -> dict[str, Any]:
        ticket, config, driver = await self._authorized_ticket(upload_id)
        completed_id = ticket.get("attachment_id")
        if completed_id:
            attachment = await self.service.repo.get_by_id(int(completed_id))
            if attachment:
                return {
                    "attachment": attachment,
                    "url": self.service._build_client_access_url(attachment),
                    "used_bytes": await self.service.repo.sum_size()
                    if not self.platform
                    else 0,
                }
        verified = await driver.verify_object(
            ticket["path"], int(ticket["size"]), ticket.get("digest")
        )
        if not verified:
            await driver.delete(ticket["path"])
            await _remove_ticket(upload_id)
            raise StorageError(data={"reason": "direct_upload_integrity_failed"})
        digest = ticket.get("digest")
        result = UploadResult(
            path=ticket["path"],
            url=await driver.get_url(
                ticket["path"], visibility=StorageVisibility(ticket["visibility"])
            ),
            size=int(ticket["size"]),
            hash=digest or "",
            mime_type=ticket.get("mime_type") or "application/octet-stream",
            driver=config.driver,
        )
        visibility = AttachmentVisibility(ticket["visibility"])
        if self.platform:
            existing = (
                await self.service.repo.get_by_hash(
                    ticket.get("digest") or "",
                    tenant_id=self.tenant_id,
                    driver=config.driver,
                    visibility=visibility.value,
                )
                if digest
                else None
            )
            reusable = (
                existing
                and await verify_reusable_attachment(
                    self.db,
                    existing,
                    file_hash=digest,
                    size=result.size,
                    storage_config=config,
                    storage_scope="platform",
                )
                if existing and digest
                else False
            )
        else:
            existing = (
                await self.service._find_reusable_attachment(
                    ticket.get("digest") or "",
                    driver=config.driver,
                    visibility=visibility,
                    source=self.source,
                    uploader_id=self.actor_id,
                )
                if digest
                else None
            )
            reusable = (
                existing
                and await verify_reusable_attachment(
                    self.db,
                    existing,
                    file_hash=digest,
                    size=result.size,
                    storage_config=config,
                    storage_scope=(
                        "platform"
                        if (await self.service._get_storage_mode()) == "platform"
                        else "tenant"
                    ),
                )
                if existing and digest
                else False
            )
        if reusable and existing:
            await driver.delete(ticket["path"])
            await _remove_ticket(upload_id)
            return {
                "attachment": existing,
                "url": self.service._build_client_access_url(existing),
                "used_bytes": await self.service.repo.sum_size()
                if not self.platform
                else 0,
            }
        transaction = current_upload_transaction(self.db)
        if transaction:
            transaction.track_object(driver, ticket["path"])
        if self.platform:
            attachment = await self.service._create_attachment(
                tenant_id=self.tenant_id,
                filename=ticket["filename"],
                storage_path=ticket["path"],
                upload_result=result,
                visibility=visibility,
                source=self.source,
                uploader_id=self.actor_id,
                business_type=ticket.get("business_type"),
                business_id=ticket.get("business_id"),
                metadata={"sha256": digest} if digest else None,
                storage_config=config,
                storage_scope="platform",
            )
            used = 0
        else:
            attachment = await self.service._create_attachment(
                filename=ticket["filename"],
                storage_path=ticket["path"],
                upload_result=result,
                visibility=visibility,
                source=self.source,
                uploader_id=self.actor_id,
                business_type=ticket.get("business_type"),
                business_id=ticket.get("business_id"),
                metadata={"sha256": digest} if digest else None,
                storage_config=config,
                storage_scope=(
                    "platform"
                    if (await self.service._get_storage_mode()) == "platform"
                    else "tenant"
                ),
            )
            used = await self.service.repo.sum_size()
        if transaction:
            remove_chunk_session_after_commit(
                self.db,
                lambda: _update_ticket(
                    upload_id,
                    {"attachment_id": attachment.id, "completed": True},
                ),
            )
        else:
            await _update_ticket(
                upload_id, {"attachment_id": attachment.id, "completed": True}
            )
        return {
            "attachment": attachment,
            "url": self.service._build_client_access_url(attachment),
            "used_bytes": used,
        }

    async def abort(self, upload_id: str) -> None:
        ticket, _config, driver = await self._authorized_ticket(
            upload_id, allow_expired=True
        )
        if ticket.get("completed"):
            await _remove_ticket(upload_id)
            return
        await driver.delete(ticket["path"])
        await _remove_ticket(upload_id)


__all__ = ["DirectUploadService"]
