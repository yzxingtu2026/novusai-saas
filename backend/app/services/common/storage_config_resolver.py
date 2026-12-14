"""
存储配置解析器 / Storage Configuration Resolver

集中存储配置解析逻辑 / Centralizes storage config resolution logic shared by:
- tenant/attachment_service.py
- tenant/attachment_download_service.py
- system/attachment_service.py

Three-mode resolution chain (priority high → low):
1. custom      — tenant self-configured storage (Mode 3)
2. admin_override — admin-specified per-tenant storage (Mode 2)
3. platform    — global platform storage (Mode 1)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.configs.service import PLATFORM_TENANT_ID, ConfigService
from app.core.i18n import _
from app.enums import ErrorCode
from app.enums.attachment import AttachmentVisibility
from app.exceptions import BusinessException
from app.storage import StorageConfig, StorageVisibility

if TYPE_CHECKING:
    from app.models.tenant.attachment import Attachment


ATTACHMENT_STORAGE_SNAPSHOT_KEY = "_storage_snapshot"


def _qiniu_storage_location(config: StorageConfig) -> dict[str, str]:
    """Record the bucket and prefix consumed by the native Qiniu driver."""
    options = config.options or {}
    return {
        "bucket": str(config.root_path or options.get("bucket") or ""),
        "prefix": str(options.get("prefix") or "").strip("/"),
    }


def build_attachment_storage_snapshot(
    storage_config: StorageConfig,
    scope: str,
) -> dict[str, Any]:
    """Build a non-secret storage snapshot stored on attachment.meta."""
    snapshot: dict[str, Any] = {
        "scope": scope,
        "driver": storage_config.driver,
        "root_path": storage_config.root_path,
        "base_url": storage_config.base_url,
    }
    if storage_config.driver == "qiniu-kodo":
        snapshot["location"] = _qiniu_storage_location(storage_config)
    return snapshot


def merge_attachment_storage_snapshot(
    metadata: dict | None,
    storage_config: StorageConfig,
    scope: str,
) -> dict:
    """Merge internal storage snapshot into attachment DB metadata."""
    merged = metadata.copy() if metadata else {}
    merged[ATTACHMENT_STORAGE_SNAPSHOT_KEY] = build_attachment_storage_snapshot(
        storage_config,
        scope,
    )
    return merged


def strip_internal_attachment_meta(metadata: dict | None) -> dict | None:
    """Drop DB-only internal metadata before writing object metadata."""
    if not metadata:
        return None
    cleaned = {
        key: value
        for key, value in metadata.items()
        if key != ATTACHMENT_STORAGE_SNAPSHOT_KEY
    }
    return cleaned or None


def infer_attachment_storage_scope(
    meta: dict | None,
    path: str,
    tenant_id: int | None,
) -> str | None:
    """Infer whether an attachment originally used platform or tenant storage."""
    snapshot = (
        meta.get(ATTACHMENT_STORAGE_SNAPSHOT_KEY) if isinstance(meta, dict) else None
    )
    if isinstance(snapshot, dict):
        scope = snapshot.get("scope")
        if scope in {"platform", "tenant"}:
            return scope

    normalized_path = (path or "").lstrip("/")
    if normalized_path.startswith("platform/"):
        return "platform"
    if tenant_id is not None and normalized_path.startswith(f"tenants/{tenant_id}/"):
        return "platform"
    if tenant_id is not None and tenant_id > PLATFORM_TENANT_ID:
        return "tenant"
    return None


def _storage_snapshot_matches_config(
    snapshot: dict[str, Any] | None,
    config: StorageConfig,
    *,
    attachment_base_url: str | None = None,
) -> bool:
    if not isinstance(snapshot, dict):
        return config.driver != "qiniu-kodo" or attachment_base_url == config.base_url
    snapshot_driver = snapshot.get("driver")
    if snapshot_driver and snapshot_driver != config.driver:
        return False
    snapshot_root_path = snapshot.get("root_path")
    if snapshot_root_path and snapshot_root_path != config.root_path:
        return False
    snapshot_base_url = snapshot.get("base_url")
    same_base_url = (
        snapshot_base_url == config.base_url
        if config.driver == "qiniu-kodo"
        else not snapshot_base_url or snapshot_base_url == config.base_url
    )
    if config.driver != "qiniu-kodo" or snapshot_driver != config.driver:
        return same_base_url
    if "location" not in snapshot:
        return same_base_url
    location = snapshot["location"]
    current_location = _qiniu_storage_location(config)
    return (
        snapshot.get("scope") in {"tenant", "platform"}
        and bool(snapshot_root_path)
        and isinstance(location, dict)
        and location.get("bucket") == current_location["bucket"]
        and location.get("prefix") == current_location["prefix"]
    )


def effective_read_visibility(
    config: StorageConfig, attachment: Attachment
) -> StorageVisibility:
    """Resolve delivery after authorization without changing the persisted grant."""
    if attachment.driver != "qiniu-kodo":
        return StorageVisibility(attachment.visibility)
    if not matches_qiniu_location(attachment, config):
        raise BusinessException(message=_("error.common.invalid_parameter"))
    effective = resolve_upload_visibility(
        config, AttachmentVisibility(attachment.visibility)
    )
    return StorageVisibility(effective.value)


def matches_qiniu_location(attachment: Attachment, config: StorageConfig) -> bool:
    """Only sign the original key. A legacy domain cannot prove a new prefix."""
    if config.driver != "qiniu-kodo":
        return False
    path = attachment.path
    if not path or "\\" in path or any(p in {"", ".", ".."} for p in path.split("/")):
        return False
    meta = getattr(attachment, "meta", None) or {}
    if not isinstance(meta, dict):
        return False
    owner = getattr(attachment, "tenant_id", None)
    if path.startswith("tenants/") and (
        not owner or not path.startswith(f"tenants/{owner}/")
    ):
        return False
    if owner and path.startswith("platform/"):
        return False
    saved = meta.get(ATTACHMENT_STORAGE_SNAPSHOT_KEY) or {}
    if not isinstance(saved, dict):
        return False
    if "location" in saved:
        if saved.get("driver") != config.driver:
            return False
        return _storage_snapshot_matches_config(saved, config)
    domain = saved.get("base_url") or getattr(attachment, "base_url", None)
    return bool(
        domain
        and domain == config.base_url
        and not str((config.options or {}).get("prefix") or "").strip("/")
    )


def resolve_upload_visibility(
    config: StorageConfig, requested: AttachmentVisibility
) -> AttachmentVisibility:
    """Use fixed bucket visibility before dedup, writes and metadata persistence."""
    from app.storage.manager import storage_manager

    driver = storage_manager.get_driver_class(config.driver)
    supported = driver.get_supported_visibilities(config) if driver else ()
    choices = set(supported)
    if not choices or not choices <= {"private", "public"}:
        raise BusinessException(message=_("config.storage.driver_not_available"))
    if len(choices) == 1:
        return AttachmentVisibility(next(iter(choices)))
    return requested


class StorageConfigResolver:
    """
    共享存储配置解析器 / Shared storage configuration resolver.

    Resolves StorageConfig from platform or tenant settings,
    supporting three modes: platform / admin_override / custom.
    """

    def __init__(self, db: AsyncSession):
        self._config_service = ConfigService(db)

    async def get_storage_mode(self, tenant_id: int) -> str:
        """
        获取企业有效存储模式 / Get effective storage mode for tenant.

        解析规则：
        1. tenant_storage_mode == 'custom' 且该企业的 self_config 开关打开 → 'custom'
        2. tenant_storage_mode == 'admin_override' 且该企业有驱动配置 → 'admin_override'
        3. 其他情况 → 'platform'

        注意：自主配置权限是逐企业控制的（tenant_storage_self_config_enabled），
        不依赖全局开关，管理员可以为个别企业单独开启。

        Returns:
            'platform' | 'admin_override' | 'custom'
        """
        mode = await self._config_service.get_tenant_config(
            tenant_id,
            "tenant_storage_mode",
            default="platform",
        )
        mode = str(mode)
        tenant_enabled = False
        driver = None
        if mode == "custom":
            tenant_enabled = await self._config_service.get_tenant_config(
                tenant_id, "tenant_storage_self_config_enabled", default=False
            )
        if mode == "admin_override":
            driver = await self._config_service.get_tenant_config(
                tenant_id, "tenant_storage_driver", default=None
            )
        return self.get_effective_storage_mode(mode, tenant_enabled, driver)

    @staticmethod
    def get_effective_storage_mode(
        mode: object, tenant_enabled: object, driver: object
    ) -> str:
        if mode == "custom" and tenant_enabled:
            return "custom"
        if mode == "admin_override" and driver:
            return "admin_override"
        return "platform"

    async def resolve_platform_config(self) -> StorageConfig:
        """
        解析平台管理的存储配置 / Resolve platform-managed storage configuration.

        Returns:
            StorageConfig for the platform storage driver
        """
        driver = await self._config_service.get_platform_config(
            "platform_storage_driver", default="local"
        )
        if str(driver) == "local":
            from app.storage import LOCAL_STORAGE_ROOT

            root_path = str(LOCAL_STORAGE_ROOT)
        else:
            root_path = await self._config_service.get_platform_config(
                "platform_storage_root_path", default=""
            )
        base_url = await self._config_service.get_platform_config(
            "platform_storage_base_url", default=None
        )
        options = await self._config_service.get_platform_config(
            "platform_storage_options", default={}
        )
        return StorageConfig(
            driver=str(driver),
            root_path=str(root_path),
            base_url=base_url,
            options=options or {},
        )

    async def resolve_tenant_config(self, tenant_id: int) -> StorageConfig:
        """
        解析企业级存储配置（Mode 2 或 3）/ Resolve tenant-level storage configuration (Mode 2 or Mode 3).

        Used for both admin_override and custom modes — they share the same
        tenant_storage_* config keys.

        Args:
            tenant_id: Tenant ID

        Returns:
            StorageConfig for the tenant's storage driver

        Raises:
            BusinessException: If driver is local or root_path is empty
        """
        driver = await self._config_service.get_tenant_config(
            tenant_id, "tenant_storage_driver", default="s3"
        )
        if str(driver) == "local":
            raise BusinessException(
                message=_("error.common.invalid_parameter"),
                code=ErrorCode.INVALID_PARAMETER,
            )
        root_path = await self._config_service.get_tenant_config(
            tenant_id, "tenant_storage_root_path", default=""
        )
        if not root_path:
            raise BusinessException(
                message=_("error.common.invalid_parameter"),
                code=ErrorCode.INVALID_PARAMETER,
            )
        base_url = await self._config_service.get_tenant_config(
            tenant_id, "tenant_storage_base_url", default=None
        )
        options = await self._config_service.get_tenant_config(
            tenant_id, "tenant_storage_options", default={}
        )
        return StorageConfig(
            driver=str(driver),
            root_path=str(root_path),
            base_url=base_url,
            options=options or {},
        )

    async def _check_driver_available(self, config: StorageConfig) -> None:
        """
        校验配置中的驱动已在 StorageManager 注册 / Verify the driver in config is actually registered in StorageManager.

        Raises BusinessException with friendly message if driver plugin is
        not installed/enabled, instead of letting StorageManager raise a
        raw StorageConfigError that becomes a 500.
        """
        from app.storage.manager import storage_manager

        if storage_manager.has_driver(config.driver):
            return

        from app.services.system.plugin_read_model_service import PluginReadModelService

        catalog = await PluginReadModelService(
            self._config_service.db
        ).get_storage_driver_catalog(names={config.driver})
        if not any(item["is_available"] for item in catalog):
            raise BusinessException(
                message=_("config.storage.driver_not_available"),
                code=ErrorCode.INVALID_PARAMETER,
            )

    async def resolve_config(
        self, storage_mode: str, tenant_id: int = PLATFORM_TENANT_ID
    ) -> StorageConfig:
        """
        按模式解析存储配置 / Resolve storage config based on mode.

        Args:
            storage_mode: 'platform' | 'admin_override' | 'custom'
            tenant_id: Tenant ID (required for non-platform modes)

        Returns:
            StorageConfig
        """
        if storage_mode in ("custom", "admin_override") and tenant_id:
            config = await self.resolve_tenant_config(tenant_id)
        else:
            config = await self.resolve_platform_config()
        await self._check_driver_available(config)
        return config

    async def resolve_context(self, tenant_id: int) -> tuple[str, StorageConfig, bool]:
        """
        解析企业完整存储上下文 / Resolve full storage context for a tenant.

        Returns:
            (storage_mode, storage_config, apply_quota)
            apply_quota is always True — storage quota from tenant plan
            applies globally regardless of storage mode
        """
        storage_mode = await self.get_storage_mode(tenant_id)
        storage_config = await self.resolve_config(storage_mode, tenant_id)
        apply_quota = True
        return storage_mode, storage_config, apply_quota

    async def resolve_for_attachment(
        self, driver: str, tenant_id: int = PLATFORM_TENANT_ID
    ) -> StorageConfig:
        """
        解析已有附件的存储配置 / Resolve storage config for an existing attachment.

        Core principle: always use the driver that matches the attachment's
        original storage, regardless of the tenant's current storage mode.
        This ensures that files uploaded under a previous storage config
        (e.g. local) remain accessible after the platform/tenant switches
        to a different storage driver (e.g. S3/OSS).

        Resolution order:
        1. driver == "local" → always return local StorageConfig
        2. driver matches tenant config → use tenant config
        3. driver matches platform config → use platform config
        4. driver registered but no matching config → construct minimal config
        5. driver not registered → raise error

        Args:
            driver: The driver recorded on the attachment
            tenant_id: Tenant ID

        Returns:
            StorageConfig matching the attachment's storage driver
        """
        # Local files always live on local disk, regardless of current config / 本地文件恒在本地盘 / local files stay on disk
        if driver == "local":
            from app.storage import LOCAL_STORAGE_ROOT

            return StorageConfig(
                driver="local",
                root_path=str(LOCAL_STORAGE_ROOT),
                base_url=None,
                options={},
            )

        # For cloud drivers, try tenant config first if applicable / 云端先读租户配置 / tenant config first
        if tenant_id:
            storage_mode = await self.get_storage_mode(tenant_id)
            if storage_mode in ("custom", "admin_override"):
                try:
                    config = await self.resolve_tenant_config(tenant_id)
                except BusinessException:
                    pass
                else:
                    if config.driver == driver:
                        await self._check_driver_available(config)
                        return config

        # Fall back to platform config / 回退平台配置 / fall back platform config
        config = await self.resolve_platform_config()
        if config.driver == driver:
            await self._check_driver_available(config)
            return config

        # Driver mismatch: attachment was stored on a different driver
        # than the current config. This happens after a storage migration.
        # Still try to use platform config if it was the original source.
        # As last resort, check if the driver is at least registered. / 最后回退 API 代理 / last-resort API proxy
        from app.storage.manager import storage_manager

        if storage_manager.has_driver(driver):
            # Driver is available (plugin enabled) but no matching config.
            # Return platform config — the caller will get a driver instance
            # but it won't have the right credentials for this driver.
            # Log a warning so admins are aware of the config gap. / 驱动可用但缺配置 / driver enabled missing config
            from app.core.logging import LogManager

            logger = LogManager.get_logger("storage")
            logger.warning(
                "Attachment driver '{}' does not match current config driver '{}'. "
                "File may not be accessible. Consider migrating old attachments.",
                driver,
                config.driver,
            )
        await self._check_driver_available(config)
        return config

    async def resolve_for_attachment_record(
        self,
        attachment: Attachment,
        *,
        strict_scope: bool = False,
    ) -> StorageConfig:
        """Resolve storage config for a full attachment record using snapshot/path hints."""
        effective_tenant_id = (
            attachment.tenant_id
            if attachment.tenant_id is not None
            else PLATFORM_TENANT_ID
        )
        scope = infer_attachment_storage_scope(
            getattr(attachment, "meta", None),
            getattr(attachment, "path", ""),
            getattr(attachment, "tenant_id", None),
        )
        snapshot = (
            getattr(attachment, "meta", {}).get(ATTACHMENT_STORAGE_SNAPSHOT_KEY)
            if isinstance(getattr(attachment, "meta", None), dict)
            else None
        )

        if strict_scope and (
            not isinstance(snapshot, dict) or "location" not in snapshot
        ):
            # Legacy records can only prove their original download domain.
            snapshot = dict(snapshot) if isinstance(snapshot, dict) else {}
            domain = snapshot.get("base_url") or getattr(attachment, "base_url", None)
            if not domain:
                raise BusinessException(message=_("error.common.invalid_parameter"))
            snapshot["base_url"] = domain

        if scope == "platform":
            config = await self.resolve_platform_config()
            if config.driver == attachment.driver:
                if strict_scope and not matches_qiniu_location(attachment, config):
                    raise BusinessException(message=_("error.common.invalid_parameter"))
                if not _storage_snapshot_matches_config(
                    snapshot,
                    config,
                    attachment_base_url=getattr(attachment, "base_url", None),
                ):
                    raise BusinessException(
                        message=_("error.common.invalid_parameter"),
                        code=ErrorCode.INVALID_PARAMETER,
                    )
                await self._check_driver_available(config)
                return config
            if attachment.driver == "qiniu-kodo":
                raise BusinessException(
                    message=_("error.common.invalid_parameter"),
                    code=ErrorCode.INVALID_PARAMETER,
                )

        if scope == "tenant" and attachment.tenant_id is not None:
            try:
                config = await self.resolve_tenant_config(attachment.tenant_id)
            except BusinessException:
                if attachment.driver == "qiniu-kodo":
                    raise
                pass
            else:
                if config.driver == attachment.driver:
                    if strict_scope and not matches_qiniu_location(attachment, config):
                        raise BusinessException(
                            message=_("error.common.invalid_parameter")
                        )
                    if not _storage_snapshot_matches_config(
                        snapshot,
                        config,
                        attachment_base_url=getattr(attachment, "base_url", None),
                    ):
                        raise BusinessException(
                            message=_("error.common.invalid_parameter"),
                            code=ErrorCode.INVALID_PARAMETER,
                        )
                    await self._check_driver_available(config)
                    return config
                if attachment.driver == "qiniu-kodo":
                    raise BusinessException(
                        message=_("error.common.invalid_parameter"),
                        code=ErrorCode.INVALID_PARAMETER,
                    )

        if strict_scope:
            # Don't sign a guest preview with another storage owner's configuration.
            raise BusinessException(message=_("error.common.invalid_parameter"))

        return await self.resolve_for_attachment(
            driver=attachment.driver,
            tenant_id=effective_tenant_id,
        )


__all__ = [
    "ATTACHMENT_STORAGE_SNAPSHOT_KEY",
    "StorageConfigResolver",
    "resolve_upload_visibility",
    "effective_read_visibility",
    "matches_qiniu_location",
    "build_attachment_storage_snapshot",
    "infer_attachment_storage_scope",
    "merge_attachment_storage_snapshot",
    "strip_internal_attachment_meta",
]
