"""Attachment object compensation follows the database commit outcome."""

from __future__ import annotations

import asyncio
import tempfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.exceptions import StorageError
from app.services.common.attachment_upload_transaction import (
    attachment_upload_transaction,
    current_upload_transaction,
    open_upload_temp_file,
    remove_chunk_session_after_commit,
    tracked_object_put,
)
from app.storage.base import StorageConfig
from app.storage.drivers.local import LocalStorageDriver


def _db(
    *,
    flush_error: Exception | None = None,
    commit_error: Exception | None = None,
    rollback_error: Exception | None = None,
):
    session = SimpleNamespace(info={}, root=None, in_nested_transaction=lambda: False)
    session.get_transaction = lambda: session.root

    async def begin():
        session.root = object()
        return session.root

    async def flush():
        if flush_error:
            raise flush_error

    async def commit():
        if commit_error:
            raise commit_error
        session.root = None

    async def rollback():
        if rollback_error:
            raise rollback_error
        session.root = None

    session.begin = AsyncMock(side_effect=begin)
    session.flush = AsyncMock(side_effect=flush)
    session.commit = AsyncMock(side_effect=commit)
    session.rollback = AsyncMock(side_effect=rollback)
    return session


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
            current_upload_transaction(db).track_temp(str(temporary))
            await tracked_object_put(db, driver, "new/unique-key", driver.put)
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
                current_upload_transaction(db).track_object(driver, "new/key")
        assert driver.delete.await_count == int(should_delete)


@pytest.mark.asyncio
async def test_constraint_rejection_at_flush_compensates_object():
    db = _db(
        flush_error=IntegrityError("insert attachment", {}, Exception("duplicate"))
    )
    driver = SimpleNamespace(delete=AsyncMock())
    with pytest.raises(IntegrityError):
        async with attachment_upload_transaction(db):
            current_upload_transaction(db).track_object(driver, "new/key")
    driver.delete.assert_awaited_once_with("new/key")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sqlstate", "connection_invalidated", "should_delete"),
    [
        ("23505", False, True),
        ("23505", True, False),
        ("08006", False, False),
        (None, False, False),
    ],
)
async def test_only_confirmed_postgresql_commit_rejection_can_compensate(
    sqlstate, connection_invalidated, should_delete
):
    rejection = Exception("deferred failure")
    rejection.sqlstate = sqlstate
    db = _db(
        commit_error=IntegrityError(
            None, None, rejection, connection_invalidated=connection_invalidated
        )
    )
    driver = SimpleNamespace(delete=AsyncMock(return_value=True))
    with pytest.raises(IntegrityError):
        async with attachment_upload_transaction(db):
            current_upload_transaction(db).track_object(driver, "new/key")
    assert driver.delete.await_count == int(should_delete)
    db.commit.assert_awaited_once()
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_success_is_committed_before_context_returns():
    db = _db()
    driver = SimpleNamespace(delete=AsyncMock())
    async with attachment_upload_transaction(db):
        current_upload_transaction(db).track_object(driver, "new/key")
        db.commit.assert_not_awaited()
    db.commit.assert_awaited_once()
    driver.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_chunk_session_is_removed_only_after_commit():
    remove_session = AsyncMock()
    db = _db()
    async with attachment_upload_transaction(db):
        assert remove_chunk_session_after_commit(db, remove_session)
        remove_session.assert_not_awaited()
    remove_session.assert_awaited_once()

    remove_session.reset_mock()
    with pytest.raises(ValueError):
        async with attachment_upload_transaction(db):
            assert remove_chunk_session_after_commit(db, remove_session)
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
                db,
                driver,
                "tenant/unique.txt",
                lambda: driver.put("tenant/unique.txt", BytesIO(b"data")),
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
            await tracked_object_put(db, driver, "new/key", driver.put)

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
            current_upload_transaction(db).track_object(driver, "new/key")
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
            current_upload_transaction(db).track_object(driver, "new/key")

    task = asyncio.create_task(upload())
    await started.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    driver.delete.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rollback_failure_keeps_a_proven_object():
    db = _db(rollback_error=OSError("rollback transport lost"))
    driver = SimpleNamespace(delete=AsyncMock(return_value=True))
    with pytest.raises(ValueError, match="response failed"):
        async with attachment_upload_transaction(db):
            current_upload_transaction(db).track_object(driver, "new/key")
            raise ValueError("response failed")
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    driver.delete.assert_not_awaited()
    assert db.info == {}


@pytest.mark.asyncio
async def test_replaced_root_is_never_committed_or_used_to_compensate():
    db = _db()
    replacement_root = object()
    driver = SimpleNamespace(delete=AsyncMock(return_value=True))
    with pytest.raises(RuntimeError, match="root transaction changed"):
        async with attachment_upload_transaction(db):
            current_upload_transaction(db).track_object(driver, "new/key")
            db.root = replacement_root
    assert db.get_transaction() is replacement_root
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()
    driver.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_caught_provider_failure_aborts_commit_and_keeps_unproven_key():
    db = _db()
    driver = SimpleNamespace(
        put=AsyncMock(side_effect=[object(), OSError("receipt unavailable")]),
        delete=AsyncMock(return_value=True),
    )
    with pytest.raises(StorageError) as caught:
        async with attachment_upload_transaction(db):
            await tracked_object_put(db, driver, "new/proven", driver.put)
            with pytest.raises(OSError, match="receipt unavailable"):
                await tracked_object_put(db, driver, "new/unproven", driver.put)
    assert caught.value.data == {"reason": "attachment_upload_transaction_aborted"}
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()
    driver.delete.assert_awaited_once_with("new/proven")


@pytest.mark.asyncio
async def test_another_database_session_does_not_share_an_upload_owner():
    db, other_db = _db(), _db()
    driver = SimpleNamespace(put=AsyncMock(), delete=AsyncMock(return_value=True))
    with pytest.raises(ValueError, match="response failed"):
        async with attachment_upload_transaction(db):
            await tracked_object_put(db, driver, "new/owned", driver.put)
            await tracked_object_put(other_db, driver, "new/independent", driver.put)
            raise ValueError("response failed")
    driver.delete.assert_awaited_once_with("new/owned")
    other_db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_pending_cancel_at_route_return_starts_no_flush_or_commit():
    db = _db()
    driver = SimpleNamespace(delete=AsyncMock(return_value=True))

    async def upload():
        async with attachment_upload_transaction(db):
            current_upload_transaction(db).track_object(driver, "new/key")
            asyncio.current_task().cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(upload())
    db.flush.assert_not_awaited()
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()
    driver.delete.assert_awaited_once_with("new/key")


def test_staging_error_closes_the_temporary_file_before_cleanup(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with (
        pytest.raises(OSError, match="failed to write"),
        open_upload_temp_file() as staged,
    ):
        path = Path(staged.name)
        assert path.exists()
        raise OSError("failed to write")
    assert staged.closed
    assert not path.exists()
