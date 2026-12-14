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
        driver="qiniu-kodo",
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
