"""Behavioral tests with isolated storage and synthetic attachments."""

import hashlib
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.responses import RedirectResponse

from app.exceptions import (
    BusinessException,
    StorageConfigError,
    StorageError,
    StorageNotFoundError,
)
from app.services.common.attachment_integrity import verify_reusable_attachment
from app.services.common.image_process_service import ImageProcessService
from app.services.common.storage_config_resolver import (
    StorageConfigResolver,
    merge_attachment_storage_snapshot,
)
from app.services.tenant.attachment_download_service import AttachmentDownloadService
from app.storage import StorageConfig, storage_manager
from app.utils.image import ImageProcessParams

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]
BODY = b"fictional test bytes"
DIGEST = hashlib.sha256(BODY).hexdigest()


def candidate(config, **changes):
    row = {
        "id": 8,
        "tenant_id": 7,
        "path": "tenants/7/test.png",
        "visibility": "public",
        "size": len(BODY),
        "hash": DIGEST,
        "driver": config.driver,
        "base_url": config.base_url,
        "meta": merge_attachment_storage_snapshot(None, config, "platform")
        if config.driver != "local"
        else {},
        "mime_type": "image/png",
        "business_type": None,
        "status": "active",
        "is_deleted": False,
    }
    return SimpleNamespace(**{**row, **changes})


async def verify(row, config):
    return await verify_reusable_attachment(
        None,
        row,
        file_hash=DIGEST,
        size=len(BODY),
        storage_scope="platform",
        storage_config=config,
    )


async def test_local_missing_and_same_length_damage_are_not_hits(tmp_path):
    config = StorageConfig(driver="local", root_path=str(tmp_path))
    row = candidate(config)
    path = tmp_path / row.path
    path.parent.mkdir(parents=True)
    assert not await verify(row, config)
    for bad in (b"!" * len(BODY), BODY[:-1], BODY + b"!"):
        path.write_bytes(bad)
        assert not await verify(row, config)
    path.write_bytes(BODY)
    assert await verify(row, config)
    row.hash = "0" * 64
    assert not await verify(row, config)
    row.hash = DIGEST
    row.size += 1
    assert not await verify(row, config)


@pytest.fixture
def cloud(monkeypatch):
    config = StorageConfig(
        driver="qiniu-kodo",
        root_path="fixture",
        base_url="https://old.example.test",
        options={"is_private": False, "prefix": "media"},
    )
    row = candidate(config)
    config.base_url = "https://cdn.example.test"

    class Driver:
        def __init__(self, config):
            self.config = config

        @classmethod
        def get_supported_visibilities(cls, config):
            return ("private",) if config.options["is_private"] else ("public",)

        async def get_url(self, path, *, expires, visibility):
            assert expires > 0
            return f"{self.config.base_url}/media/{path}" + (
                "?signed" if visibility.value == "private" else ""
            )

        async def get_image_url(self, path, params, *, expires, visibility):
            assert params.width > 0
            return await self.get_url(path, expires=expires, visibility=visibility)

        def supports_native_image_processing(self, visibility):
            return visibility.value in {"public", "private"}

        get = AsyncMock()
        exists = AsyncMock()

    monkeypatch.setitem(storage_manager._drivers, config.driver, Driver)
    monkeypatch.setattr(
        StorageConfigResolver, "resolve_platform_config", AsyncMock(return_value=config)
    )
    return config, row, Driver


async def test_404_requires_origin_confirmation(cloud):
    config, row, driver = cloud
    driver.get.side_effect = StorageNotFoundError()
    driver.exists.return_value = True
    with pytest.raises(StorageError):
        await verify(row, config)
    driver.exists.side_effect = StorageError()
    with pytest.raises(StorageError):
        await verify(row, config)
    driver.exists.side_effect = None
    driver.exists.return_value = False
    assert not await verify(row, config)
    driver.exists.assert_awaited_with(row.path)


@pytest.mark.parametrize("failure", [StorageConfigError, StorageError, TimeoutError])
async def test_outage_is_not_a_miss(cloud, failure):
    config, row, driver = cloud
    driver.get.side_effect = failure()
    with pytest.raises(failure):
        await verify(row, config)
    driver.exists.assert_not_awaited()


async def test_cloud_checks_every_byte_and_closes_stream(cloud):
    config, row, driver = cloud
    for body in (BODY, b"x" * len(BODY)):
        stream = BytesIO(body)
        driver.get.return_value = stream
        assert await verify(row, config) == (body == BODY)
        assert stream.closed
    config.options["prefix"] = "moved"
    assert not await verify(row, config)
    assert driver.get.await_count == 2


@pytest.mark.parametrize(
    ("original", "private"), [("public", True), ("private", False)]
)
async def test_preview_and_variant_follow_bucket_without_relaxing_grants(
    cloud, original, private
):
    config, row, driver = cloud
    row.visibility = original
    config.options["is_private"] = private
    access = AttachmentDownloadService(None)
    with pytest.raises(BusinessException):
        await access.validate_access(row, None)
    token = access.create_access_token(row, 300, False)
    await access.validate_access(row, token)
    url = await access._get_access_url(row, 300, True)
    expected = "https://cdn.example.test/media/tenants/7/test.png" + (
        "?signed" if private else ""
    )
    assert url == expected
    assert (
        access.apply_business_cache_policy(row, RedirectResponse(url)).headers[
            "cache-control"
        ]
        == "private, no-store"
    )
    images = ImageProcessService(None, tenant_id=7)
    params = ImageProcessParams(width=640)
    assert await images.get_processed_image_response(row, params) == expected
    assert await images.get_image_url(row, params) == expected
    assert row.visibility == original
    for prop, value in (("prefix", "changed"), ("bucket", "changed")):
        if prop == "bucket":
            config.root_path = value
        else:
            config.options[prop] = value
        with pytest.raises(BusinessException):
            await access._get_access_url(row, 300, True)
        with pytest.raises(BusinessException):
            await images.get_processed_image_response(row, params)
        config.options["prefix"] = "media"
        config.root_path = "fixture"


async def test_signing_failure_never_uses_historical_direct_link(cloud, monkeypatch):
    config, row, driver = cloud
    config.options["is_private"] = True
    monkeypatch.setattr(driver, "get_url", AsyncMock(side_effect=StorageError()))
    with pytest.raises(StorageError):
        await AttachmentDownloadService(None)._get_access_url(row, 300, True)
    with pytest.raises(StorageError):
        await ImageProcessService(None).get_image_url(row, ImageProcessParams(width=40))


@pytest.mark.parametrize(
    "case",
    [
        "correct",
        "same_length",
        "too_large",
        "truncated",
        "outage",
        "deleted",
        "stale",
        "stat_error",
        "invalid_stat",
        "multi",
    ],
)
async def test_kodo_stream_validation_with_offline_transport(monkeypatch, case):
    import httpx

    from tests.test_storage_plugins import _load_plugin_driver_module

    module = _load_plugin_driver_module("qiniu-kodo")
    cls = module.KodoStorageDriver
    driver = cls.__new__(cls)
    endpoint = "https://fixture.example.test/file"
    monkeypatch.setattr(cls, "get_url", AsyncMock(return_value=endpoint))
    url = httpx.URL(endpoint)
    monkeypatch.setattr(
        module, "resolve_public_http", AsyncMock(return_value=(url, url, url.host))
    )

    import json
    from base64 import urlsafe_b64encode
    from unittest.mock import Mock

    source = BODY if case != "multi" else b"x" * (4 * 1024 * 1024) + b"last"
    cached = source
    if case == "same_length":
        cached = BODY[:5] + b"x" * len(BODY[5:])
    if case == "too_large":
        cached += b"!"
    if case == "truncated":
        cached = BODY[:5]
    original = b"z" * len(source) if case == "stale" else cached

    def block_hash(data):
        return hashlib.sha1(data, usedforsecurity=False).digest()

    if case == "multi":
        raw = bytes([150]) + block_hash(block_hash(original[:-4]) + block_hash(b"last"))
    else:
        raw = bytes([22]) + block_hash(original)
    payload = {"fsize": len(original), "hash": urlsafe_b64encode(raw).decode()}
    status = {"deleted": 612, "stat_error": 503, "invalid_stat": 612}.get(case, 200)
    reply = payload if status == 200 else {"error": "missing"}
    info = SimpleNamespace(
        status_code=status,
        text_body=json.dumps(reply),
        req_id="" if case == "invalid_stat" else "offline",
        exception=None,
    )
    driver.prefix = "files"
    driver.bucket_name = "fixture"
    driver.bucket_manager = SimpleNamespace(
        stat=Mock(return_value=(payload if status == 200 else None, info))
    )

    class Content(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield cached[:5]
            if case == "outage":
                raise httpx.ReadTimeout("fixture")
            yield cached[5:]

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, stream=Content())

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(handle), **kw),
    )
    if case in {"outage", "stale", "stat_error", "invalid_stat"}:
        with pytest.raises(StorageError):
            await driver.verify_object("file", len(BODY), DIGEST)
    else:
        assert await driver.verify_object(
            "file", len(source), hashlib.sha256(source).hexdigest()
        ) == (case in {"correct", "multi"})
    if case != "outage":
        driver.bucket_manager.stat.assert_called_once_with("fixture", "files/file")
