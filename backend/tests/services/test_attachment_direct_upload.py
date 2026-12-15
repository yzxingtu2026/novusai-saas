"""Behavioral checks. All provider calls use isolated synthetic objects."""

import importlib.util
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.base_model import Base, utc_now
from app.exceptions import BusinessException, StorageError
from app.models.tenant.attachment import Attachment
from app.models.tenant.direct_upload import DirectUpload
from app.services.common.attachment_direct_upload import DirectUploadService
from app.services.common.attachment_integrity import verify_reusable_attachment
from app.services.common.image_process_service import _attachment_image_url
from app.services.common.storage_config_resolver import (
    StorageConfigResolver,
    merge_attachment_storage_snapshot,
)
from app.storage import StorageConfig, storage_manager
from app.storage.base import StorageVisibility
from app.utils.image import ImageProcessParams

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]
TAG = "FiB4lVuvDL6NJWgFPP5bM4wO9J_V"


def config(bucket="example"):
    return StorageConfig(
        "qiniu-kodo",
        bucket,
        "https://media.example.com",
        {
            "is_private": False,
            "access_key": "fixture",
            "secret_key": "test-only",
            "prefix": "prefix",
        },
    )


def kodo():
    pytest.importorskip("qiniu")
    path = Path(__file__).parents[2] / "plugins/qiniu-kodo/backend/driver.py"
    spec = importlib.util.spec_from_file_location("direct_test_kodo", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_provider_policy_and_native_image_url(monkeypatch):
    module = kodo()
    driver = module.KodoStorageDriver(config())
    monkeypatch.setattr(
        module, "_upload_endpoint", lambda *_args: "https://up-z2.qiniup.com"
    )
    result = await driver.create_direct_upload_form(
        "tenants/1/random.png", size=2345, mime_type="image/png"
    )
    _, _, policy = module.qiniu.Auth.up_token_decode(result["fields"]["token"])
    assert policy["scope"] == "example:prefix/tenants/1/random.png"
    assert policy["insertOnly"] == 1
    assert policy["mimeLimit"] == "image/png"
    assert policy["fsizeMin"] == policy["fsizeLimit"] == 2345
    assert result["expires_in"] == 600
    assert result["upload_url"] == "https://up-z2.qiniup.com"
    assert "test-only" not in repr(result)

    async def forbidden(*args):
        pytest.fail("no stat or read needed for known image size")

    monkeypatch.setattr(driver, "get_info", forbidden)
    file = SimpleNamespace(driver="qiniu-kodo", size=200, path="tenants/1/file.png")
    params = ImageProcessParams(width=200)
    url = await _attachment_image_url(
        driver, file, params, visibility=StorageVisibility.PUBLIC
    )
    assert "imageView2" in url and "w/200" in url
    file.size = 40 * 1024 * 1024
    assert "imageView2" not in await _attachment_image_url(
        driver, file, params, visibility=StorageVisibility.PUBLIC
    )
    private = config()
    private.options["is_private"] = True
    signed = await _attachment_image_url(
        module.KodoStorageDriver(private),
        file,
        params,
        visibility=StorageVisibility.PRIVATE,
    )
    assert "token=" in signed and "e=" in signed


class Provider:
    def __init__(self):
        self.stat = (123, "image/png", TAG)
        self.deleted = []

    async def inspect_direct_upload(self, _path):
        if isinstance(self.stat, Exception):
            raise self.stat
        return self.stat

    async def create_direct_upload_form(self, path, **_kwargs):
        return {
            "fields": {"key": path, "token": "fixture"},
            "expires_in": 600,
            "upload_url": "https://up.qiniup.com",
        }

    async def delete(self, path):
        self.deleted.append(path)
        return True


async def test_binding_claim_rollback_and_cleanup(monkeypatch):
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[Attachment.__table__, DirectUpload.__table__]
            )
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = Provider()
    monkeypatch.setattr(storage_manager, "get_driver", lambda _cfg: provider)

    async def context(self, tenant_id):
        return "platform", config(), True

    monkeypatch.setattr(StorageConfigResolver, "resolve_context", context)
    args = {
        "tenant_id": 7,
        "actor": "user:12",
        "purpose": "ordinary",
        "config": config(),
    }
    path = "tenants/7/random.png"
    async with factory() as db:
        svc = DirectUploadService(db)
        issued = await svc.issue(
            **args, path=path, size=123, mime_type="image/png", metadata={"etag": TAG}
        )
        await db.commit()
        args["upload_id"] = issued["upload_id"]
        for other in [
            {"tenant_id": 8},
            {"actor": "user:13"},
            {"purpose": "other"},
            {"config": config("another")},
        ]:
            with pytest.raises(BusinessException):
                await svc.claim(**{**args, **other})
        for bad in [
            (124, "image/png", TAG),
            (123, "image/png", "x" * 28),
            (123, "image/jpeg", TAG),
        ]:
            provider.stat = bad
            with pytest.raises(BusinessException):
                await svc.claim(**args)
        provider.stat = StorageError()
        with pytest.raises(StorageError):
            await svc.claim(**args)
        provider.stat = (123, "image/png", TAG)
        record = await svc.claim(**args)
        assert record.path == path and record.attachment_id is None
        await db.rollback()
        await svc.abort(**args)
        await db.commit()
        with pytest.raises(BusinessException):
            await svc.claim(**args)
        assert await svc.reap_one() is None and not provider.deleted
        record = await db.get(DirectUpload, args["upload_id"])
        record.sweep_at = record.expires_at = utc_now() - timedelta(seconds=1)
        await db.commit()
        assert await svc.reap_one() == "settled"
        await db.commit()
        assert provider.deleted == [path]
    await engine.dispose()


async def test_native_reuse_never_reads_body(monkeypatch):
    driver = Provider()
    monkeypatch.setattr(storage_manager, "get_driver", lambda _cfg: driver)
    cfg = config()
    tag = "qetag:" + TAG
    file = SimpleNamespace(
        driver="qiniu-kodo",
        tenant_id=7,
        hash=tag,
        size=123,
        path="tenants/7/p.png",
        visibility="public",
        base_url=cfg.base_url,
        business_type=None,
        meta=merge_attachment_storage_snapshot({}, cfg, "platform"),
    )

    async def verify():
        return await verify_reusable_attachment(
            None,
            file,
            file_hash=tag,
            size=123,
            storage_config=cfg,
            storage_scope="platform",
        )

    assert await verify() is True
    driver.stat = (123, "image/png", "a" * 28)
    assert await verify() is False
    driver.stat = StorageError()
    with pytest.raises(StorageError):
        await verify()
