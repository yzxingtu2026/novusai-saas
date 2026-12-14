"""Behavioral coverage for fixed buckets and guest-only branding."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.enums.attachment import AttachmentVisibility
from app.exceptions import BusinessException, NotFoundException
from app.services.common import public_brand_images as brand
from app.services.common.storage_config_resolver import resolve_upload_visibility
from app.storage import StorageConfig, storage_manager


@pytest.mark.parametrize(
    "choices,requested,expected",
    [
        (("public",), "private", "public"),
        (("private",), "public", "private"),
        (("private", "public"), "public", "public"),
        (("private", "public"), "private", "private"),
        ((), "private", None),
        (("public", "unknown"), "public", None),
    ],
)
def test_effective_storage_visibility(monkeypatch, choices, requested, expected):
    driver = SimpleNamespace(get_supported_visibilities=lambda _: choices)
    monkeypatch.setattr(storage_manager, "get_driver_class", lambda _: driver)
    config = StorageConfig(driver="fixture", root_path="fixture")
    if expected is None:
        with pytest.raises(BusinessException):
            resolve_upload_visibility(config, AttachmentVisibility(requested))
    else:
        assert (
            resolve_upload_visibility(config, AttachmentVisibility(requested)).value
            == expected
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "slot",
    [
        "tenant_logo",
        "tenant_logo_dark",
        "tenant_favicon",
        "tenant_login_bg",
        "site_logo",
        "logo_dark",
        "site_favicon",
    ],
)
async def test_private_brand_uses_short_preview_bound_to_configured_owner(
    monkeypatch, slot
):
    tenant_slot = slot.startswith("tenant_")
    tenant = {slot: "11"} if tenant_slot else {}
    platform = {} if tenant_slot else {slot: "11"}
    config = SimpleNamespace(
        get_tenant_configs_by_group=AsyncMock(return_value=tenant),
        get_platform_configs_by_group=AsyncMock(return_value=platform),
    )
    monkeypatch.setattr(brand, "ConfigService", lambda _: config)
    service = brand.AttachmentDownloadService
    attachment = SimpleNamespace(
        id=11,
        tenant_id=4 if tenant_slot else 0,
        visibility="private",
        status="active",
        is_deleted=False,
        mime_type="image/png",
        business_type=None,
        driver="local",
        size=55,
    )
    monkeypatch.setattr(service, "get_attachment", AsyncMock(return_value=attachment))
    monkeypatch.setattr(service, "_record_download", AsyncMock())
    before = int(time.time())
    response = await brand.public_brand_image(None, 11, tenant_id=4)
    assert response.headers["cache-control"] == "private, no-store"
    location = urlsplit(response.headers["location"])
    assert location.path == "/api/public/attachments/11/access"
    query = parse_qs(location.query)
    assert before + 299 <= int(query["exp"][0]) <= int(time.time()) + 301
    service.verify_access_sign(11, query["exp"][0], query["sign"][0])
    payload = service(None).verify_access_token(query["token"][0])
    assert (payload["tenant_id"], payload["attachment_id"], payload["preview"]) == (
        attachment.tenant_id,
        11,
        True,
    )
    assert before + 299 <= payload["exp"] <= int(time.time()) + 301
    if not tenant_slot:
        assert (await brand.public_brand_image(None, 11)).status_code == 307
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 12, tenant_id=4)
    for field, bad in [
        ("tenant_id", 5),
        ("mime_type", "text/html"),
        ("status", "disabled"),
        ("is_deleted", True),
        ("business_type", "design_asset"),
    ]:
        original = getattr(attachment, field)
        setattr(attachment, field, bad)
        with pytest.raises(NotFoundException):
            await brand.public_brand_image(None, 11, tenant_id=4)
        setattr(attachment, field, original)
    tenant.clear()
    platform.clear()
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 11, tenant_id=4)


@pytest.mark.asyncio
async def test_brand_cloud_redirect_preserves_signed_url_and_rejects_unowned_slots(
    monkeypatch,
):
    config = SimpleNamespace(
        get_tenant_configs_by_group=AsyncMock(return_value={"tenant_logo": "9"}),
        get_platform_configs_by_group=AsyncMock(return_value={"site_logo": "8"}),
    )
    monkeypatch.setattr(brand, "ConfigService", lambda _: config)
    attachment = SimpleNamespace(
        id=9,
        tenant_id=4,
        driver="s3",
        path="brand.png",
        mime_type="image/png",
        business_type=None,
        visibility="private",
        status="active",
        is_deleted=False,
        size=300,
    )
    service = brand.AttachmentDownloadService
    monkeypatch.setattr(service, "get_attachment", AsyncMock(return_value=attachment))
    monkeypatch.setattr(service, "_record_download", AsyncMock())
    signed = "https://fixture.example/brand.png?e=fictional&token=synthetic"
    resolved = AsyncMock(return_value=signed)
    monkeypatch.setattr(service, "_get_access_url", resolved)
    response = await brand.public_brand_image(None, 9, tenant_id=4)
    resolved.assert_awaited_once_with(attachment, 300, True)
    assert response.headers["location"] == signed
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 8, tenant_id=4)
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 9)
    resolved.return_value = "/api/public/attachments/9/access"
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 9, tenant_id=4)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "original,private,expected",
    [
        ("public", True, "private"),
        ("private", False, "public"),
        ("public", False, "public"),
        ("private", True, "private"),
    ],
)
async def test_brand_after_bucket_permission_change(
    monkeypatch, original, private, expected
):
    """A matching bucket signs the active brand with current policy only."""
    attachment = SimpleNamespace(
        id=9,
        tenant_id=4,
        driver="qiniu-kodo",
        path="brand.png",
        size=300,
        mime_type="image/png",
        business_type=None,
        visibility=original,
        status="active",
        is_deleted=False,
        base_url="https://old.example.test",
        meta={
            "_storage_snapshot": {
                "scope": "tenant",
                "driver": "qiniu-kodo",
                "root_path": "fixture",
                "base_url": "https://old.example.test",
                "location": {"bucket": "fixture", "prefix": ""},
            }
        },
    )
    config = StorageConfig(
        driver=attachment.driver,
        root_path="fixture",
        base_url="https://current.example.test",
        options={"is_private": private},
    )
    settings = SimpleNamespace(
        get_tenant_configs_by_group=AsyncMock(return_value={"tenant_logo": "9"}),
        get_platform_configs_by_group=AsyncMock(return_value={}),
    )

    class FixtureDriver:
        def __init__(self, cfg):
            self.config = cfg

        @classmethod
        def get_supported_visibilities(cls, cfg):
            return ("private",) if cfg.options["is_private"] else ("public",)

        async def get_url(self, path, expires, visibility):
            assert expires == 300 and visibility.value == expected
            return f"{self.config.base_url}/{path}" + (
                "?e=fixture&token=test" if visibility.value == "private" else ""
            )

    monkeypatch.setitem(storage_manager._drivers, config.driver, FixtureDriver)
    monkeypatch.setattr(brand, "ConfigService", lambda _: settings)
    monkeypatch.setattr(
        brand.StorageConfigResolver,
        "resolve_tenant_config",
        AsyncMock(return_value=config),
    )
    service = brand.AttachmentDownloadService
    monkeypatch.setattr(service, "get_attachment", AsyncMock(return_value=attachment))
    recorded = AsyncMock()
    monkeypatch.setattr(service, "record_download", recorded)
    response = await brand.public_brand_image(None, 9, tenant_id=4)
    assert response.headers["location"] == "https://current.example.test/brand.png" + (
        "?e=fixture&token=test" if private else ""
    )
    assert response.headers["cache-control"] == "private, no-store"
    assert attachment.visibility == original
    recorded.assert_awaited_once_with(attachment)
    # A different bucket, driver or prefix must never yield the old direct link.
    for field, bad in [
        ("root_path", "different"),
        ("driver", "local"),
        ("options", {"is_private": private, "prefix": "elsewhere"}),
    ]:
        previous = getattr(config, field)
        setattr(config, field, bad)
        with pytest.raises(NotFoundException):
            await brand.public_brand_image(None, 9, tenant_id=4)
        setattr(config, field, previous)
    monkeypatch.setattr(
        FixtureDriver, "get_url", AsyncMock(side_effect=brand.StorageError())
    )
    with pytest.raises(NotFoundException):
        await brand.public_brand_image(None, 9, tenant_id=4)
    recorded.assert_awaited_once_with(attachment)


@pytest.mark.asyncio
async def test_brand_legacy_origin_must_be_known_and_match(monkeypatch):
    config = StorageConfig(
        driver="qiniu-kodo",
        root_path="fixture",
        base_url="https://original.example.test",
    )
    record = SimpleNamespace(
        tenant_id=4, driver=config.driver, path="brand.png", meta={}, base_url=""
    )
    resolver = brand.StorageConfigResolver(None)
    monkeypatch.setattr(
        resolver, "resolve_tenant_config", AsyncMock(return_value=config)
    )
    monkeypatch.setattr(resolver, "_check_driver_available", AsyncMock())
    for origin in ("", "https://different.example.test"):
        record.base_url = origin
        with pytest.raises(BusinessException):
            await resolver.resolve_for_attachment_record(record, strict_scope=True)
    record.base_url = config.base_url
    matched = await resolver.resolve_for_attachment_record(record, strict_scope=True)
    assert matched.base_url == record.base_url and record.meta == {}


@pytest.mark.asyncio
async def test_public_defaults_do_not_shadow_a_tenant_favicon():
    original = {"site_logo": "11", "logo_dark": "22", "site_name": "Fixture"}
    db = AsyncMock()
    db.scalars.return_value = [
        SimpleNamespace(
            id=11,
            tenant_id=0,
            is_deleted=False,
            status="active",
            visibility="private",
            mime_type="image/png",
            business_type=None,
        ),
        SimpleNamespace(
            id=22,
            tenant_id=4,
            is_deleted=False,
            status="active",
            visibility="private",
            mime_type="image/png",
            business_type=None,
        ),
    ]
    filtered = await brand.public_platform_brand_config(db, original)
    assert filtered == {"site_logo": "11", "logo_dark": "", "site_name": "Fixture"}
    assert original["logo_dark"] == "22"
    assert brand._owner(22, 4, {"tenant_favicon": "22"}, original) == 4
    with pytest.raises(NotFoundException):
        brand._owner(22, 5, {}, filtered)
