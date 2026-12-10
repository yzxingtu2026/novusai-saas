"""Behavioral: Qiniu download domain rotation preserves stored object identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.enums import ErrorCode
from app.exceptions import BusinessException
from app.models.tenant.attachment import Attachment
from app.services.common.storage_config_resolver import (
    ATTACHMENT_STORAGE_SNAPSHOT_KEY,
    StorageConfigResolver,
    build_attachment_storage_snapshot,
)
from app.storage.base import StorageConfig

pytestmark = pytest.mark.behavioral

_BUCKET = "fictional-object-bucket"
_OLD_BASE = "https://old.fixture.invalid"
_NEW_BASE = "https://current.fixture.invalid"
_PATH = "2026/12/09/fictional-logo.png"


def qiniu_config(base_url: str, *, bucket: str = _BUCKET, prefix: str = "media"):
    return StorageConfig(
        driver="qiniu-kodo",
        root_path=bucket,
        base_url=base_url,
        options={"bucket": bucket, "prefix": prefix},
    )


@pytest.fixture(params=[SimpleNamespace, Attachment], ids=["record", "orm"])
def attachment_and_resolver(monkeypatch, request):
    attachment = request.param(
        driver="qiniu-kodo",
        tenant_id=23,
        path=_PATH,
        base_url=_OLD_BASE,
        meta={
            ATTACHMENT_STORAGE_SNAPSHOT_KEY: build_attachment_storage_snapshot(
                qiniu_config(_OLD_BASE), "tenant"
            )
        },
    )
    resolver = StorageConfigResolver(AsyncMock())
    tenant_config = AsyncMock(return_value=qiniu_config(_NEW_BASE))
    monkeypatch.setattr(resolver, "resolve_tenant_config", tenant_config)
    monkeypatch.setattr(resolver, "resolve_platform_config", AsyncMock())
    monkeypatch.setattr(resolver, "_check_driver_available", AsyncMock())
    return attachment, resolver, tenant_config


@pytest.mark.asyncio
async def test_domain_change_preserves_the_original_tenant_bucket_and_prefix(
    attachment_and_resolver,
):
    attachment, resolver, tenant_config = attachment_and_resolver

    current = await resolver.resolve_for_attachment_record(attachment)

    assert current.base_url == _NEW_BASE
    assert current.options == {"bucket": _BUCKET, "prefix": "media"}
    assert attachment.path == _PATH
    saved = attachment.meta[ATTACHMENT_STORAGE_SNAPSHOT_KEY]
    assert saved["base_url"] == _OLD_BASE
    assert saved["location"]["bucket"] == _BUCKET
    assert saved["location"]["prefix"] == "media"
    tenant_config.assert_awaited_once_with(23)
    resolver.resolve_platform_config.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("base_url", [_OLD_BASE, _NEW_BASE])
@pytest.mark.parametrize(
    ("bucket", "prefix"),
    [("different-bucket", "media"), (_BUCKET, "different-prefix")],
)
async def test_storage_location_change_rejects_the_current_config(
    attachment_and_resolver, base_url, bucket, prefix
):
    attachment, resolver, tenant_config = attachment_and_resolver
    tenant_config.return_value = qiniu_config(base_url, bucket=bucket, prefix=prefix)

    with pytest.raises(BusinessException) as error:
        await resolver.resolve_for_attachment_record(attachment)

    assert error.value.code == ErrorCode.INVALID_PARAMETER
    resolver.resolve_platform_config.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_snapshot_requires_its_original_base_url_until_repaired(
    attachment_and_resolver,
):
    attachment, resolver, tenant_config = attachment_and_resolver
    attachment.meta[ATTACHMENT_STORAGE_SNAPSHOT_KEY].pop("location")

    with pytest.raises(BusinessException) as error:
        await resolver.resolve_for_attachment_record(attachment)
    assert error.value.code == ErrorCode.INVALID_PARAMETER

    tenant_config.return_value = qiniu_config(_OLD_BASE)
    assert (
        await resolver.resolve_for_attachment_record(attachment)
    ).base_url == _OLD_BASE


@pytest.mark.asyncio
async def test_record_without_snapshot_keeps_its_original_domain(
    attachment_and_resolver,
):
    attachment, resolver, tenant_config = attachment_and_resolver
    attachment.meta = None
    with pytest.raises(BusinessException) as error:
        await resolver.resolve_for_attachment_record(attachment)
    assert error.value.code == ErrorCode.INVALID_PARAMETER
    tenant_config.return_value = qiniu_config(_OLD_BASE)
    assert (
        await resolver.resolve_for_attachment_record(attachment)
    ).base_url == _OLD_BASE
    resolver.resolve_platform_config.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_does_not_use_another_driver_or_scope(attachment_and_resolver):
    attachment, resolver, tenant_config = attachment_and_resolver
    tenant_config.return_value = StorageConfig(driver="local", root_path="fixture")
    with pytest.raises(BusinessException) as error:
        await resolver.resolve_for_attachment_record(attachment)
    assert error.value.code == ErrorCode.INVALID_PARAMETER
    resolver.resolve_platform_config.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_tenant_configuration_does_not_try_platform(
    attachment_and_resolver,
):
    attachment, resolver, tenant_config = attachment_and_resolver
    tenant_config.side_effect = BusinessException(code=ErrorCode.INVALID_PARAMETER)
    with pytest.raises(BusinessException) as error:
        await resolver.resolve_for_attachment_record(attachment)
    assert error.value.code == ErrorCode.INVALID_PARAMETER
    resolver.resolve_platform_config.assert_not_awaited()
