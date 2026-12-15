"""Verify an authorized, scoped candidate before reusing its bytes."""

from __future__ import annotations

import hashlib
import re
from typing import BinaryIO

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import StorageError, StorageNotFoundError
from app.models.tenant.attachment import Attachment
from app.services.common.storage_config_resolver import (
    ATTACHMENT_STORAGE_SNAPSHOT_KEY,
    StorageConfigResolver,
    _storage_snapshot_matches_config,
    infer_attachment_storage_scope,
    matches_qiniu_location,
)
from app.storage import StorageConfig, storage_manager
from app.storage.drivers.local import LocalStorageDriver


def _matches(stream: BinaryIO, size: int, digest: str | None) -> bool:
    sha = hashlib.sha256()
    total = 0
    while chunk := stream.read(min(1024 * 1024, size + 1 - total)):
        total += len(chunk)
        if total > size:
            return False
        sha.update(chunk)
    return total == size and (digest is None or sha.hexdigest() == digest)


def _matches_local(
    driver: LocalStorageDriver, path: str, size: int, digest: str | None
) -> bool:
    target = driver._full_path(path)
    if not target.is_relative_to(driver.root.resolve()):
        raise StorageError()
    try:
        with target.open("rb") as stream:
            return _matches(stream, size, digest)
    except FileNotFoundError:
        return False
    except OSError:
        raise StorageError() from None


async def verify_reusable_attachment(
    db: AsyncSession,
    attachment: Attachment,
    *,
    file_hash: str | None,
    size: int | None,
    storage_config: StorageConfig | None = None,
    storage_scope: str | None = None,
) -> bool:
    """Verify actual content. Only legacy references without a hash use size alone.

    A failed read is not evidence of corruption. Propagate provider, configuration
    and permission errors so callers cannot turn an outage into a replacement.
    """
    if (size is not None and attachment.size != size) or attachment.size < 0:
        return False
    is_qetag = (
        attachment.driver == "qiniu-kodo"
        and isinstance(file_hash, str)
        and re.fullmatch(r"qetag:[A-Za-z0-9_-]{28}", file_hash) is not None
    )
    if attachment.hash != file_hash or (
        file_hash is not None and len(file_hash) != 64 and not is_qetag
    ):
        return False

    if storage_config is None:
        storage_config = await StorageConfigResolver(db).resolve_for_attachment_record(
            attachment, strict_scope=attachment.driver == "qiniu-kodo"
        )
    else:
        meta = attachment.meta or {}
        snapshot = meta.get(ATTACHMENT_STORAGE_SNAPSHOT_KEY)
        if (
            attachment.driver != storage_config.driver
            or infer_attachment_storage_scope(
                meta, attachment.path, attachment.tenant_id
            )
            != storage_scope
            or not _storage_snapshot_matches_config(
                snapshot, storage_config, attachment_base_url=attachment.base_url
            )
        ):
            return False
        if storage_config.driver == "qiniu-kodo" and not matches_qiniu_location(
            attachment, storage_config
        ):
            return False

    driver = storage_manager.get_driver(storage_config)
    try:
        if is_qetag:
            actual_size, _mime, etag = await driver.inspect_direct_upload(
                attachment.path
            )
            return actual_size == attachment.size and file_hash == f"qetag:{etag}"
        if isinstance(driver, LocalStorageDriver):
            return await anyio.to_thread.run_sync(
                _matches_local, driver, attachment.path, attachment.size, file_hash
            )
        if storage_config.driver == "qiniu-kodo" and callable(
            getattr(type(driver), "verify_object", None)
        ):
            return await driver.verify_object(
                attachment.path, attachment.size, file_hash
            )
        stream = await driver.get(attachment.path)
        try:
            return await anyio.to_thread.run_sync(
                _matches, stream, attachment.size, file_hash
            )
        finally:
            stream.close()
    except StorageNotFoundError:
        # Only a missing source key confirms a CDN 404.
        if (
            storage_config.driver == "qiniu-kodo"
            and (
                await storage_manager.get_driver(storage_config).exists(attachment.path)
            )
            is not False
        ):
            raise StorageError(data={"reason": "qiniu_download_failed"}) from None
        return False
