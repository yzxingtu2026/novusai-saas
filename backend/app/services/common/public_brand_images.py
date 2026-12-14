"""Short-lived guest previews for the active public brand only."""

from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.configs.service import PLATFORM_TENANT_ID, ConfigService
from app.core.i18n import _
from app.enums.attachment import AttachmentVisibility
from app.exceptions import BusinessException, NotFoundException, StorageError
from app.models.tenant.attachment import Attachment
from app.services.common.storage_config_resolver import (
    StorageConfigResolver,
    resolve_upload_visibility,
)
from app.services.tenant.attachment_download_service import AttachmentDownloadService
from app.storage import StorageVisibility, storage_manager

_BRAND_SLOTS = (
    ("tenant_logo", "site_logo"),
    ("tenant_logo_dark", "logo_dark"),
    ("tenant_favicon", "site_favicon"),
    ("tenant_login_bg", None),
)
_IMAGE_TYPES = {
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/x-icon",
    "image/vnd.microsoft.icon",
    "image/ico",
}


def _usable_image(attachment: Attachment, owner_id: int) -> bool:
    return (
        attachment.tenant_id == owner_id
        and not attachment.is_deleted
        and attachment.status == "active"
        and attachment.visibility in {"public", "private"}
        and (attachment.mime_type or "").partition(";")[0].strip().lower()
        in _IMAGE_TYPES
        and attachment.business_type
        not in {"design_asset", "design_export", "design_font"}
    )


async def public_platform_brand_config(db: AsyncSession, config: dict) -> dict:
    """Omit unusable platform images from public responses without changing saved settings."""
    slots = {
        key: str(config[key]).strip()
        for _, key in _BRAND_SLOTS
        if key and config.get(key)
    }
    ids = {
        int(value)
        for value in slots.values()
        if value.isascii()
        and value.isdigit()
        and len(value) <= 10
        and 0 < int(value) <= 2_147_483_647
    }
    if not ids:
        return config
    images = await db.scalars(
        select(Attachment).where(
            Attachment.tenant_id == PLATFORM_TENANT_ID, Attachment.id.in_(ids)
        )
    )
    allowed = {str(row.id) for row in images if _usable_image(row, PLATFORM_TENANT_ID)}
    # A group may be cached. Do not mutate the shared configuration.
    return {
        **config,
        **{
            key: ""
            for key, value in slots.items()
            if value.isdecimal() and value not in allowed
        },
    }


def _owner(
    attachment_id: int, tenant_id: int | None, tenant: dict, platform: dict
) -> int:
    # Check all explicit tenant slots first. An older platform default can
    # point to the same ID as a later slot (for example, the tenant favicon).
    if tenant_id and any(
        str(tenant.get(key) or "").strip() == str(attachment_id)
        for key, _ in _BRAND_SLOTS
    ):
        return tenant_id
    if any(
        not tenant.get(key)
        and fallback
        and str(platform.get(fallback) or "").strip() == str(attachment_id)
        for key, fallback in _BRAND_SLOTS
    ):
        return PLATFORM_TENANT_ID
    raise NotFoundException(message=_("error.common.not_found"))


async def _qiniu_brand_url(db: AsyncSession, attachment: Attachment) -> str:
    """Only a verified brand may follow a bucket permission change without rewriting the file."""
    try:
        config = await StorageConfigResolver(db).resolve_for_attachment_record(
            attachment, strict_scope=True
        )
        if config.driver != attachment.driver:
            raise NotFoundException(message=_("error.common.not_found"))
        effective = resolve_upload_visibility(
            config, AttachmentVisibility(attachment.visibility)
        )
        driver = storage_manager.get_driver(config)
        return await driver.get_url(
            attachment.path, expires=300, visibility=StorageVisibility(effective.value)
        )
    except (BusinessException, StorageError) as exc:
        # Never fall back to an old public CDN URL on signing or location errors.
        raise NotFoundException(message=_("error.common.not_found")) from exc


async def public_brand_image(
    db: AsyncSession, attachment_id: int, *, tenant_id: int | None = None
) -> RedirectResponse:
    """Resolve ownership from the configured slot, never a caller-supplied owner."""
    if not 0 < attachment_id <= 2_147_483_647:
        raise NotFoundException(message=_("error.common.not_found"))
    configs = ConfigService(db)
    tenant = {}
    if tenant_id is not None:
        if tenant_id <= 0:
            raise NotFoundException(message=_("error.common.not_found"))
        for group in ("tenant_general", "tenant_appearance"):
            tenant.update(
                await configs.get_tenant_configs_by_group(
                    tenant_id=tenant_id, group_code=group
                )
            )
    platform = await configs.get_platform_configs_by_group(
        group_code="platform_general"
    )
    owner_id = _owner(attachment_id, tenant_id, tenant, platform)
    service = AttachmentDownloadService(db)
    attachment = await service.get_attachment(attachment_id)
    if not _usable_image(attachment, owner_id):
        raise NotFoundException(message=_("error.common.not_found"))
    if attachment.driver == "qiniu-kodo":
        url = await _qiniu_brand_url(db, attachment)
        await service.record_download(attachment)
    else:
        url = await service.get_redirect_url(attachment, expires=300, preview=True)
    if attachment.driver != "local" and url.startswith("/api/"):
        raise NotFoundException(message=_("error.common.not_found"))
    return RedirectResponse(
        url,
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        },
    )
