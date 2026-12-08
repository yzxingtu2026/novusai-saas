"""Settle attachment uploads against the actual database commit result."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from pathlib import Path
from typing import Any, BinaryIO, TypeVar

import anyio
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction

from app.core.logging import get_storage_logger
from app.exceptions import StorageError
from app.services.common.attachment_upload_io import finish_upload_io
from app.storage.base import StorageDriver

_T = TypeVar("_T")
_OWNER_KEY = "_attachment_upload_transaction"
logger = get_storage_logger()


class AttachmentUploadTransaction:
    def __init__(self, db: AsyncSession, root: AsyncSessionTransaction):
        self.db = db
        self.root = root
        self.objects: list[tuple[StorageDriver, str]] = []
        self.temp_paths: set[str] = set()
        self.after_commit: list[Callable[[], Awaitable[Any]]] = []
        self.committed = False
        self.commit_rejected = False
        self.write_failed = False

    def owns_root(self) -> bool:
        return (
            self.db.get_transaction() is self.root
            and not self.db.in_nested_transaction()
        )

    def require_commit_ready(self) -> None:
        if not self.owns_root():
            raise RuntimeError("Attachment upload root transaction changed")
        if self.write_failed:
            raise StorageError(data={"reason": "attachment_upload_transaction_aborted"})

    def track_temp(self, path: str) -> None:
        self.temp_paths.add(path)

    def track_object(self, driver: StorageDriver, path: str) -> None:
        self.objects.append((driver, path))

    async def commit(self) -> None:
        try:
            await self.db.commit()
        except IntegrityError as error:
            sqlstate = getattr(error.orig, "sqlstate", None)
            self.commit_rejected = (
                not error.connection_invalidated
                and isinstance(sqlstate, str)
                and len(sqlstate) == 5
                and sqlstate.startswith("23")
            )
            raise
        self.committed = True

    async def rollback(self, *, commit_started: bool) -> None:
        if not self.owns_root():
            self.log_retained_objects()
            return
        try:
            await self.db.rollback()
        except (Exception, asyncio.CancelledError) as error:
            logger.warning(
                "Attachment upload rollback unconfirmed ({})", type(error).__name__
            )
            self.log_retained_objects()
            return
        if commit_started and not self.commit_rejected:
            self.log_retained_objects()
            return
        for ordinal, (driver, path) in enumerate(reversed(self.objects), 1):
            try:
                if await driver.delete(path):
                    continue
            except (Exception, asyncio.CancelledError):
                pass
            logger.warning(
                "Attachment upload object cleanup unconfirmed (object={})", ordinal
            )

    def log_retained_objects(self) -> None:
        if self.objects:
            logger.warning(
                "Attachment upload objects retained for reconciliation (objects={})",
                len(self.objects),
            )

    async def finalize(self) -> None:
        for path in self.temp_paths:
            try:
                await anyio.to_thread.run_sync(
                    partial(Path(path).unlink, missing_ok=True)
                )
            except (OSError, asyncio.CancelledError) as error:
                logger.warning(
                    "Attachment upload temp cleanup unconfirmed ({})",
                    type(error).__name__,
                )
        if self.committed:
            for callback in self.after_commit:
                try:
                    await callback()
                except (Exception, asyncio.CancelledError) as error:
                    logger.warning(
                        "Committed attachment upload cleanup unconfirmed ({})",
                        type(error).__name__,
                    )


@asynccontextmanager
async def attachment_upload_transaction(db: AsyncSession) -> AsyncIterator[None]:
    if _OWNER_KEY in db.info or db.in_nested_transaction():
        raise RuntimeError("Attachment upload must own its root transaction")
    await anyio.lowlevel.checkpoint_if_cancelled()
    root = db.get_transaction()
    if root is None:
        root = await db.begin()
    transaction = AttachmentUploadTransaction(db, root)
    db.info[_OWNER_KEY] = transaction
    commit_started = False
    try:
        yield
        await anyio.lowlevel.checkpoint()
        transaction.require_commit_ready()
        await finish_upload_io(db.flush())
        await anyio.lowlevel.checkpoint()
        transaction.require_commit_ready()
        commit_started = True
        await finish_upload_io(transaction.commit())
    except BaseException:
        if not transaction.committed:
            await finish_upload_io(transaction.rollback(commit_started=commit_started))
        raise
    finally:
        try:
            await finish_upload_io(transaction.finalize())
        finally:
            if db.info.get(_OWNER_KEY) is transaction:
                db.info.pop(_OWNER_KEY)


def current_upload_transaction(db: AsyncSession) -> AttachmentUploadTransaction | None:
    transaction = db.info.get(_OWNER_KEY)
    if transaction is None:
        return None
    if transaction.db is not db:
        raise RuntimeError("Attachment upload session changed")
    transaction.require_commit_ready()
    return transaction


@contextmanager
def open_upload_temp_file() -> Iterator[BinaryIO]:
    """Close a failed staged file before unlinking it on Windows."""
    path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False) as upload:
            path = Path(upload.name)
            yield upload
    except BaseException:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                logger.warning(
                    "Attachment upload temp cleanup unconfirmed ({})",
                    type(error).__name__,
                )
        raise


async def tracked_temp_file(
    db: AsyncSession, work: Callable[[], Awaitable[tuple[str, int, str]]]
) -> tuple[str, int, str]:
    transaction = current_upload_transaction(db)
    await anyio.lowlevel.checkpoint()

    async def save() -> tuple[str, int, str]:
        result = await work()
        if transaction is not None:
            transaction.track_temp(result[0])
        return result

    return await finish_upload_io(save())


async def tracked_object_put(
    db: AsyncSession,
    driver: StorageDriver,
    path: str,
    work: Callable[[], Awaitable[_T]],
) -> _T:
    """Record a proven object even if its waiting request was cancelled."""
    transaction = current_upload_transaction(db)
    await anyio.lowlevel.checkpoint()

    async def put() -> _T:
        result = await work()
        if transaction is not None:
            transaction.track_object(driver, path)
        return result

    try:
        return await finish_upload_io(put())
    except BaseException:
        if transaction is not None:
            transaction.write_failed = True
        raise


def remove_chunk_session_after_commit(
    db: AsyncSession, callback: Callable[[], Awaitable[Any]]
) -> bool:
    transaction = current_upload_transaction(db)
    if transaction is None:
        return False
    transaction.after_commit.append(callback)
    return True
