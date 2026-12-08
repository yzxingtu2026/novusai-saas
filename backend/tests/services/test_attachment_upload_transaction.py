"""Attachment object compensation follows the database commit outcome."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.services.common.attachment_upload_transaction import (
    attachment_upload_transaction,
    current_upload_transaction,
    remove_chunk_session_after_commit,
    tracked_object_put,
)
from app.storage.base import StorageConfig
from app.storage.drivers.local import LocalStorageDriver


def _db(*, flush_error: Exception | None = None, commit_error: Exception | None = None):
    async def flush():
        if flush_error:
            raise flush_error

    async def commit():
        if commit_error:
            raise commit_error

    return SimpleNamespace(
        flush=AsyncMock(side_effect=flush),
        commit=AsyncMock(side_effect=commit),
        rollback=AsyncMock(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("driver_name", ["local", "qiniu-kodo"])
async def test_response_failure_removes_only_new_object(
    driver_name: str, tmp_path: Path
):
    db = _db()
    driver = SimpleNamespace(
        name=driver_name, put=AsyncMock(return_value=object()), delete=AsyncMock()
    )
    temporary = tmp_path / "upload"
    temporary.write_bytes(b"content")

    with pytest.raises(ValueError, match="response"):
        async with attachment_upload_transaction(db):
            current_upload_transaction().track_temp(str(temporary))
            await tracked_object_put(driver, "new/unique-key", driver.put())
            # The deduplicated old object is deliberately never registered.
            raise ValueError("response construction failed")

    driver.delete.assert_awaited_once_with("new/unique-key")
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()
    assert not temporary.exists()


@pytest.mark.asyncio
async def test_flush_failure_compensates_but_lost_commit_receipt_preserves_object():
    for error_at, should_delete in (("flush", True), ("commit", False)):
        db = _db(**{f"{error_at}_error": RuntimeError(error_at)})
        driver = SimpleNamespace(delete=AsyncMock())
        with pytest.raises(RuntimeError, match=error_at):
            async with attachment_upload_transaction(db):
                current_upload_transaction().track_object(driver, "new/key")
        assert driver.delete.await_count == int(should_delete)


@pytest.mark.asyncio
async def test_confirmed_constraint_rejection_compensates_object():
    db = _db(
        commit_error=IntegrityError("insert attachment", {}, Exception("duplicate"))
    )
    driver = SimpleNamespace(delete=AsyncMock())
    with pytest.raises(IntegrityError):
        async with attachment_upload_transaction(db):
            current_upload_transaction().track_object(driver, "new/key")
    driver.delete.assert_awaited_once_with("new/key")


@pytest.mark.asyncio
async def test_success_is_committed_before_context_returns():
    db = _db()
    driver = SimpleNamespace(delete=AsyncMock())
    async with attachment_upload_transaction(db):
        current_upload_transaction().track_object(driver, "new/key")
        db.commit.assert_not_awaited()
    db.commit.assert_awaited_once()
    driver.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_chunk_session_is_removed_only_after_commit():
    remove_session = AsyncMock()
    db = _db()
    async with attachment_upload_transaction(db):
        assert remove_chunk_session_after_commit(remove_session)
        remove_session.assert_not_awaited()
    remove_session.assert_awaited_once()

    remove_session.reset_mock()
    with pytest.raises(ValueError):
        async with attachment_upload_transaction(_db()):
            assert remove_chunk_session_after_commit(remove_session)
            raise ValueError("response failed")
    remove_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_local_object_and_metadata_are_removed_after_flush_failure(
    tmp_path: Path,
):
    driver = LocalStorageDriver(StorageConfig(driver="local", root_path=str(tmp_path)))
    db = _db(flush_error=RuntimeError("database rejected attachment"))

    with pytest.raises(RuntimeError, match="database rejected"):
        async with attachment_upload_transaction(db):
            await tracked_object_put(
                driver,
                "tenant/unique.txt",
                driver.put("tenant/unique.txt", BytesIO(b"data")),
            )
            assert await driver.exists("tenant/unique.txt")

    assert not await driver.exists("tenant/unique.txt")
    assert not (tmp_path / "tenant" / "unique.meta.json").exists()


@pytest.mark.asyncio
async def test_cancellation_during_put_waits_for_write_then_compensates():
    started = asyncio.Event()
    release = asyncio.Event()

    async def put():
        started.set()
        await release.wait()
        return object()

    driver = SimpleNamespace(put=put, delete=AsyncMock())
    db = _db()

    async def upload():
        async with attachment_upload_transaction(db):
            await tracked_object_put(driver, "new/key", driver.put())

    task = asyncio.create_task(upload())
    await started.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    driver.delete.assert_awaited_once_with("new/key")
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_before_commit_compensates_object():
    started = asyncio.Event()
    db = _db()
    driver = SimpleNamespace(delete=AsyncMock())

    async def upload():
        async with attachment_upload_transaction(db):
            current_upload_transaction().track_object(driver, "new/key")
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(upload())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    driver.delete.assert_awaited_once_with("new/key")
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_after_commit_starts_keeps_committed_object():
    started = asyncio.Event()
    release = asyncio.Event()

    async def commit():
        started.set()
        await release.wait()

    db = _db()
    db.commit.side_effect = commit
    driver = SimpleNamespace(delete=AsyncMock())

    async def upload():
        async with attachment_upload_transaction(db):
            current_upload_transaction().track_object(driver, "new/key")

    task = asyncio.create_task(upload())
    await started.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    driver.delete.assert_not_awaited()
    db.commit.assert_awaited_once()
