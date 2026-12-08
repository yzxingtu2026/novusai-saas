"""Settle attachment uploads against the actual database commit result."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

import anyio
from sqlalchemy.exc import DataError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.common.attachment_upload_io import finish_upload_io
from app.storage.base import StorageDriver

_T = TypeVar("_T")
_current: ContextVar[AttachmentUploadTransaction | None] = ContextVar(
    "attachment_upload_transaction", default=None
)
logger = logging.getLogger(__name__)


class AttachmentUploadTransaction:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.objects: list[tuple[StorageDriver, str]] = []
        self.temp_paths: set[str] = set()
        self.after_commit: list[Callable[[], Awaitable[Any]]] = []

    def track_temp(self, path: str) -> None:
        self.temp_paths.add(path)

    def track_object(self, driver: StorageDriver, path: str) -> None:
        self.objects.append((driver, path))

    def on_commit(self, callback: Callable[[], Awaitable[Any]]) -> None:
        self.after_commit.append(callback)


@asynccontextmanager
async def attachment_upload_transaction(db: AsyncSession) -> AsyncIterator[None]:
    transaction = AttachmentUploadTransaction(db)
    token = _current.set(transaction)
    committed = False
    commit_started = False
    commit_error: BaseException | None = None
    try:
        yield
        # Flush failures prove no commit occurred. A failed commit can have
        # reached PostgreSQL, so its object must be retained.
        await finish_upload_io(db.flush())
        commit_started = True

        async def commit() -> None:
            nonlocal committed, commit_error
            try:
                await db.commit()
                committed = True
            except BaseException as error:
                commit_error = error
                raise

        await finish_upload_io(commit())
    except BaseException as exc:
        if not committed:
            with anyio.CancelScope(shield=True):
                try:
                    await db.rollback()
                except BaseException:
                    logger.exception("Failed to roll back attachment upload")
                # Server-side constraint and statement errors prove the commit
                # was rejected. Transport errors can mean the receipt was lost.
                confirmed_uncommitted = not commit_started or isinstance(
                    commit_error or exc, (IntegrityError, DataError, ProgrammingError)
                )
                if confirmed_uncommitted:
                    for driver, path in transaction.objects:
                        try:
                            await driver.delete(path)
                        except BaseException:
                            logger.exception(
                                "Failed to compensate attachment object %s", path
                            )
        raise
    finally:
        with anyio.CancelScope(shield=True):
            for path in transaction.temp_paths:
                try:
                    await anyio.to_thread.run_sync(
                        partial(Path(path).unlink, missing_ok=True)
                    )
                except BaseException:
                    logger.exception("Failed to remove upload temp file %s", path)
            if committed:
                for callback in transaction.after_commit:
                    try:
                        await callback()
                    except BaseException:
                        logger.exception("Failed to finish committed attachment upload")
        _current.reset(token)


def current_upload_transaction() -> AttachmentUploadTransaction | None:
    return _current.get()


async def tracked_temp_file(
    work: Awaitable[tuple[str, int, str]],
) -> tuple[str, int, str]:
    """Register a completed temp write before cancellation can propagate."""
    transaction = _current.get()

    async def save() -> tuple[str, int, str]:
        result = await work
        if transaction is not None:
            transaction.track_temp(result[0])
        return result

    return await finish_upload_io(save())


async def tracked_object_put(
    driver: StorageDriver, path: str, work: Awaitable[_T]
) -> _T:
    """Only a successful put proves that this request created the unique key."""
    transaction = _current.get()

    async def put() -> _T:
        result = await work
        if transaction is not None:
            transaction.track_object(driver, path)
        return result

    return await finish_upload_io(put())


def remove_chunk_session_after_commit(callback: Callable[[], Awaitable[Any]]) -> bool:
    transaction = _current.get()
    if transaction is None:
        return False
    transaction.on_commit(callback)
    return True
