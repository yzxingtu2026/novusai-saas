"""Shared attachment API helpers. / 附件 API 共享辅助。"""

from __future__ import annotations

from typing import Any, Protocol

from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.configs.service import PLATFORM_TENANT_ID, ConfigService
from app.exceptions import BusinessException, StorageConfigError
from app.models.tenant.tenant import Tenant
from app.services.common.storage_config_resolver import StorageConfigResolver
from app.services.tenant.attachment_download_service import AttachmentDownloadService
from app.storage import storage_manager


async def can_preview_private_attachment(
    db: AsyncSession, actor: Any, *, tenant_admin: bool
) -> bool:
    """Use current effective permissions before embedding a private preview ticket."""
    from app.rbac.services.permission_service import PermissionService

    permissions = PermissionService(db)
    codes = (
        await permissions.get_tenant_admin_permissions(actor)
        if tenant_admin
        else await permissions.get_admin_permissions(actor)
    )
    return permissions.check_any_permission(
        codes, ["attachment:preview_url", "attachment:preview"]
    )


class AttachmentAccessService(Protocol):
    async def build_access_url(
        self,
        attachment: Any,
        *,
        expires: int,
        preview: bool,
    ) -> dict[str, Any]: ...

    async def get_attachment(self, attachment_id: int) -> Any: ...
    async def get_download_response(
        self, attachment: Any, *, preview: bool
    ) -> Response: ...
    async def get_redirect_url(
        self,
        attachment: Any,
        *,
        expires: int,
        preview: bool,
    ) -> str: ...
    async def record_download(self, attachment: Any) -> None: ...


def normalize_attachment_hash(raw_hash: str) -> str:
    """Normalize sha256-prefixed hashes received from preflight clients."""
    return raw_hash[7:] if raw_hash.startswith("sha256:") else raw_hash


async def resolve_attachment_default_visibility(config_service: ConfigService) -> str:
    """Resolve the platform-level default visibility for attachment uploads."""
    visibility = await config_service.get_platform_config(
        "platform_storage_default_visibility",
        default="private",
    )
    return str(visibility or "private")


async def resolve_attachment_upload_rules(
    config_service: ConfigService,
    *,
    db: AsyncSession | None = None,
    tenant_id: int | None = None,
    include_supported_visibilities: bool = False,
) -> dict[str, int | str | list[str]]:
    """Resolve upload rules with tenant fallback to platform defaults."""
    allowed = ""
    denied = ""
    if tenant_id is not None:
        allowed = await config_service.get_tenant_config(
            tenant_id,
            "tenant_storage_allowed_extensions",
            default="",
        )
        denied = await config_service.get_tenant_config(
            tenant_id,
            "tenant_storage_denied_extensions",
            default="",
        )

    if not allowed:
        allowed = await config_service.get_platform_config(
            "platform_storage_allowed_extensions",
            default="",
        )
    if not denied:
        denied = await config_service.get_platform_config(
            "platform_storage_denied_extensions",
            default="",
        )

    max_size = await config_service.get_platform_config(
        "platform_storage_max_file_size_mb",
        default=100,
    )
    effective_max_size_mb = int(max_size) if max_size else 100

    if tenant_id is not None and db is not None:
        result = await db.execute(
            select(Tenant)
            .options(selectinload(Tenant.tenant_plan))
            .where(Tenant.id == tenant_id, Tenant.is_deleted.is_(False))
        )
        tenant = result.scalar_one_or_none()
        if tenant is None or not tenant.has_active_plan:
            effective_max_size_mb = 0
        else:
            from app.services.tenant.quota_service import QuotaService

            plan_limit_mb = int(
                QuotaService(db, tenant).get_quota_value(
                    "max_file_size_mb",
                    0,
                )
                or 0
            )
            limits = [
                item for item in (plan_limit_mb, effective_max_size_mb) if item > 0
            ]
            effective_max_size_mb = min(limits) if limits else 0

    rules: dict[str, int | str | list[str]] = {
        "allowed_extensions": str(allowed) if allowed else "",
        "denied_extensions": str(denied) if denied else "",
        "max_file_size_mb": effective_max_size_mb,
    }
    if include_supported_visibilities:
        rules["supported_visibilities"] = (
            await resolve_attachment_supported_visibilities(db, tenant_id=tenant_id)
            if db is not None and tenant_id is not None and effective_max_size_mb > 0
            else []
        )
    return rules


async def resolve_attachment_supported_visibilities(
    db: AsyncSession, *, tenant_id: int
) -> list[str]:
    """中文: 仅投影有效驱动的可见性，配置读取异常时禁止选择。

    EN: Project only the effective driver's visibility capabilities, with no
    supported choices when storage configuration cannot be resolved.
    """
    resolver = StorageConfigResolver(db)
    try:
        if tenant_id == PLATFORM_TENANT_ID:
            config = await resolver.resolve_config("platform")
        else:
            _, config, _ = await resolver.resolve_context(tenant_id)
        driver = storage_manager.get_driver_class(config.driver)
        if driver is None:
            return []
        return [
            visibility
            for visibility in driver.get_supported_visibilities(config)
            if visibility in {"private", "public"}
        ]
    except (BusinessException, StorageConfigError):
        return []


def with_attachment_preview_url(
    data: dict[str, Any],
    *,
    tenant_id: int | None,
    driver: str | None = None,
    can_preview_private: bool = False,
) -> dict[str, Any]:
    """Inject preview_url into serialized attachment payloads."""
    resolved_tenant_id = (
        tenant_id
        if tenant_id is not None
        else data.get("tenant_id", PLATFORM_TENANT_ID)
    )
    if data.get("visibility", "private") != "public" and not can_preview_private:
        data["preview_url"] = None
        return data
    data["preview_url"] = AttachmentDownloadService.build_preview_url(
        attachment_id=data["id"],
        tenant_id=resolved_tenant_id,
        visibility="private"
        if can_preview_private and (driver or data.get("driver")) == "qiniu-kodo"
        else data.get("visibility", "private"),
    )
    return data


async def build_attachment_access_payload(
    service: AttachmentAccessService,
    *,
    attachment_id: int,
    expires: int,
    preview: bool,
) -> dict[str, Any]:
    """Build signed preview/download URL payload for attachment access endpoints."""
    attachment = await service.get_attachment(attachment_id)
    return await service.build_access_url(
        attachment,
        expires=expires,
        preview=preview,
    )


async def build_attachment_delivery_response(
    service: AttachmentAccessService,
    *,
    attachment_id: int,
    expires: int,
    preview: bool,
) -> RedirectResponse | Response:
    """Return either a local-stream response or a redirect for attachment delivery."""
    attachment = await service.get_attachment(attachment_id)
    if attachment.driver == "local":
        await service.record_download(attachment)
        return await service.get_download_response(attachment, preview=preview)
    url = await service.get_redirect_url(
        attachment,
        expires=expires,
        preview=preview,
    )
    return AttachmentDownloadService.apply_business_cache_policy(
        attachment, RedirectResponse(url=url)
    )
