"""Test type: behavioral. Real recycle-bin transactions and disk cleanup."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.models  # noqa: F401 -- register ORM relationships
from app.ai.skills import packaging
from app.enums.common import DeleteLevelEnum, RecycleStageEnum
from app.models.ai.skill_package import SkillPackage
from app.repositories.ai.skill_package_repository import SkillPackageRepository
from app.services.ai.skill_package_service import AdminSkillPackageService


@pytest_asyncio.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    raw = os.getenv("NOVUSAI_RECYCLE_BIN_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set NOVUSAI_RECYCLE_BIN_TEST_DATABASE_URL to a disposable PG")
    url = make_url(raw)
    if (
        url.get_backend_name() != "postgresql"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or not (url.database or "").endswith("_audit")
    ):
        pytest.fail("Recycle-bin tests require a disposable loopback *_audit DB")

    schema = "audit_recycle_bin_" + uuid4().hex
    setup = create_async_engine(url.set(drivername="postgresql+asyncpg"))
    engine = create_async_engine(
        setup.url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "search_path": schema,
                "statement_timeout": "10000",
            }
        },
    )
    try:
        async with setup.begin() as conn:
            await conn.execute(CreateSchema(schema))
        async with engine.begin() as conn:
            await conn.run_sync(SkillPackage.__table__.create)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        async with setup.begin() as conn:
            await conn.execute(DropSchema(schema, cascade=True, if_exists=True))
        await setup.dispose()


@pytest.fixture
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(packaging, "SKILLS_STORAGE_DIR", tmp_path)
    return tmp_path


async def seed_package(
    sessions: async_sessionmaker[AsyncSession],
    storage: Path,
    stage: str | None,
    level: str = DeleteLevelEnum.ADMIN.value,
    *,
    tenant_id: int | None = None,
    name: str = "Recycle-bin test package",
) -> tuple[int, Path]:
    async with sessions.begin() as db:
        package = SkillPackage(name=name, tenant_id=tenant_id)
        if stage is not None:
            package.soft_delete(level)
        if stage == RecycleStageEnum.GLOBAL.value:
            package.promote_to_global()
        db.add(package)
        await db.flush()
        package_id = package.id
    path = storage / str(package_id) / "payload.txt"
    path.parent.mkdir()
    path.write_bytes(b"recycle-bin package")
    return package_id, path


@pytest.mark.asyncio
async def test_recycle_bin_lock_preserves_platform_only_tenant_repository_scope(
    sessions: async_sessionmaker[AsyncSession], storage: Path
) -> None:
    package_id, path = await seed_package(
        sessions, storage, RecycleStageEnum.GLOBAL.value, tenant_id=7
    )

    async with sessions.begin() as db:
        repo = SkillPackageRepository(db, None)
        assert await repo.get_by_id(package_id, include_deleted=True) is None
        assert await repo.restore_by_id(package_id) is None

    async with sessions() as db:
        current = await db.get(SkillPackage, package_id)
        assert (current.tenant_id, current.is_deleted) == (7, True)
    assert path.read_bytes() == b"recycle-bin package"


@pytest.mark.asyncio
async def test_recycle_bin_lock_preserves_custom_repository_visibility(
    sessions: async_sessionmaker[AsyncSession], storage: Path
) -> None:
    package_id, path = await seed_package(
        sessions, storage, RecycleStageEnum.GLOBAL.value, name="online_search"
    )

    async with sessions.begin() as db:
        service = AdminSkillPackageService(db)
        assert await service.repo.get_by_id(package_id, include_deleted=True) is None
        assert await service.permanent_delete(package_id) is False

    async with sessions() as db:
        current = await db.get(SkillPackage, package_id)
        assert (current.name, current.is_deleted) == ("online_search", True)
    assert path.read_bytes() == b"recycle-bin package"


@pytest.mark.parametrize(
    ("stage", "level"),
    [
        (None, DeleteLevelEnum.ADMIN.value),
        (RecycleStageEnum.MODULE.value, DeleteLevelEnum.ADMIN.value),
        (RecycleStageEnum.GLOBAL.value, DeleteLevelEnum.TENANT.value),
    ],
    ids=["live", "module-stage", "wrong-level"],
)
@pytest.mark.asyncio
async def test_permanent_delete_only_cleans_storage_for_an_eligible_row(
    sessions: async_sessionmaker[AsyncSession],
    storage: Path,
    stage: str | None,
    level: str,
) -> None:
    package_id, path = await seed_package(sessions, storage, stage, level)

    async with sessions.begin() as db:
        assert await AdminSkillPackageService(db).permanent_delete(package_id) is False

    async with sessions() as db:
        current = await db.get(SkillPackage, package_id)
        assert current is not None
        assert (current.is_deleted, current.recycle_stage) == (stage is not None, stage)
    assert path.read_bytes() == b"recycle-bin package"


@pytest.mark.asyncio
async def test_eligible_permanent_delete_removes_the_row_and_package_files(
    sessions: async_sessionmaker[AsyncSession], storage: Path
) -> None:
    package_id, path = await seed_package(
        sessions, storage, RecycleStageEnum.GLOBAL.value
    )

    async with sessions.begin() as db:
        assert await AdminSkillPackageService(db).permanent_delete(package_id) is True
        assert path.read_bytes() == b"recycle-bin package"

    async with sessions() as db:
        assert await db.get(SkillPackage, package_id) is None
    assert not path.exists()


@pytest.mark.parametrize(
    ("savepoint", "commit"),
    [(None, False), ("rollback", True), ("release", False), ("release", True)],
    ids=[
        "rollback",
        "savepoint-rollback",
        "savepoint-release-outer-rollback",
        "savepoint-release-outer-commit",
    ],
)
@pytest.mark.asyncio
async def test_permanent_delete_cleans_storage_only_after_outer_commit(
    sessions: async_sessionmaker[AsyncSession],
    storage: Path,
    savepoint: str | None,
    commit: bool,
) -> None:
    package_id, path = await seed_package(
        sessions, storage, RecycleStageEnum.GLOBAL.value
    )
    async with sessions() as db:
        transaction = await db.begin_nested() if savepoint is not None else None
        assert await AdminSkillPackageService(db).permanent_delete(package_id) is True
        assert path.read_bytes() == b"recycle-bin package"
        if transaction is not None:
            if savepoint == "rollback":
                await transaction.rollback()
            else:
                await transaction.commit()
            assert path.read_bytes() == b"recycle-bin package"

        if commit:
            await db.commit()
        else:
            await db.rollback()

    async with sessions() as db:
        current = await db.get(SkillPackage, package_id)
        if commit and savepoint == "release":
            assert current is None
            assert not path.exists()
        else:
            assert current is not None
            assert (current.is_deleted, current.recycle_stage) == (
                True,
                RecycleStageEnum.GLOBAL.value,
            )
            assert path.read_bytes() == b"recycle-bin package"


async def wait_until_blocked(db: AsyncSession, waiter: int, holder: int) -> None:
    for _ in range(100):
        blockers = await db.scalar(
            text("SELECT pg_blocking_pids(:pid)"), {"pid": waiter}
        )
        if holder in blockers:
            return
        await asyncio.sleep(0.02)
    pytest.fail("Second recycle-bin transaction did not wait for the row lock")


@pytest.mark.parametrize(
    ("stage", "purge"),
    [
        (RecycleStageEnum.MODULE.value, False),
        (RecycleStageEnum.GLOBAL.value, True),
    ],
    ids=["promote", "permanent-delete"],
)
@pytest.mark.asyncio
async def test_recycle_bin_mutation_does_not_follow_a_concurrent_restore(
    sessions: async_sessionmaker[AsyncSession],
    storage: Path,
    stage: str,
    purge: bool,
) -> None:
    package_id, path = await seed_package(sessions, storage, stage)
    async with sessions() as holder, sessions() as waiter, sessions() as observer:
        holder_pid = await holder.scalar(text("SELECT pg_backend_pid()"))
        waiter_pid = await waiter.scalar(text("SELECT pg_backend_pid()"))
        holder_repo = AdminSkillPackageService(holder).repo
        restored = await holder_repo.restore_by_id(package_id, recycle_stage=stage)
        assert restored is not None and restored.is_deleted is False
        waiter_service = AdminSkillPackageService(waiter)
        operation = (
            waiter_service.permanent_delete(package_id)
            if purge
            else waiter_service.repo.promote_to_global_by_id(package_id)
        )
        waiting = asyncio.create_task(operation)
        try:
            await wait_until_blocked(observer, waiter_pid, holder_pid)
            await holder.commit()
            assert await asyncio.wait_for(waiting, timeout=5) is (
                False if purge else None
            )
            await waiter.commit()
        finally:
            if not waiting.done():
                waiting.cancel()
                with suppress(asyncio.CancelledError):
                    await waiting

    async with sessions() as db:
        current = await db.get(SkillPackage, package_id)
        assert current is not None
        assert (current.is_deleted, current.recycle_stage, current.deleted_at) == (
            False,
            None,
            None,
        )
    assert path.read_bytes() == b"recycle-bin package"
