"""Short-lived guest previews for the active public brand only."""

from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.configs.service import PLATFORM_TENANT_ID, ConfigService
from app.core.i18n import _
from app.exceptions import NotFoundException
from app.services.tenant.attachment_download_service import AttachmentDownloadService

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


def _owner(
    attachment_id: int, tenant_id: int | None, tenant: dict, platform: dict
) -> int:
    for key, fallback in _BRAND_SLOTS:
        configured = tenant.get(key)
        if configured:
            if str(configured).strip() == str(attachment_id) and tenant_id:
                return tenant_id
        elif fallback and str(platform.get(fallback) or "").strip() == str(
            attachment_id
        ):
            return PLATFORM_TENANT_ID
    raise NotFoundException(message=_("error.common.not_found"))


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
    if (
        attachment.tenant_id != owner_id
        or attachment.is_deleted
        or attachment.status != "active"
        or attachment.visibility not in {"public", "private"}
        or (attachment.mime_type or "").partition(";")[0].strip().lower()
        not in _IMAGE_TYPES
        or attachment.business_type in {"design_asset", "design_export", "design_font"}
    ):
        raise NotFoundException(message=_("error.common.not_found"))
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
