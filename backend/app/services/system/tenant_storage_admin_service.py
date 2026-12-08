"""Tenant storage admin service. / 平台企业存储配置服务。"""

from __future__ import annotations

from typing import Any

from app.configs.service import ConfigService
from app.core.i18n import _
from app.core.response import build_inline_error_result
from app.enums.error_code import ErrorCode
from app.exceptions import BusinessException
from app.services.common.storage_credentials import (
    invalid_storage_parameter,
    mask_storage_options,
    merge_storage_options,
    read_storage_settings,
    validate_qiniu_storage_options,
)
from app.services.system.storage_connection_probe_service import (
    StorageConnectionProbeService,
)


class TenantStorageAdminService:
    """Owns admin-side tenant storage workflows outside the controller file."""

    _STORAGE_KEYS = {
        "tenant_storage_mode",
        "tenant_storage_driver",
        "tenant_storage_root_path",
        "tenant_storage_base_url",
        "tenant_storage_options",
        "tenant_storage_self_config_enabled",
    }

    def __init__(self, db) -> None:
        self._db = db
        self._config_service = ConfigService(db)

    async def get_tenant_storage_config(self, tenant_id: int) -> dict[str, Any]:
        from app.services.common.storage_config_resolver import StorageConfigResolver

        current = await read_storage_settings(
            self._db,
            tenant_id=tenant_id,
            group_code="tenant_storage",
            keys=self._STORAGE_KEYS,
        )
        tenant_mode = current["tenant_storage_mode"]
        tenant_driver = current["tenant_storage_driver"]
        tenant_root_path = current["tenant_storage_root_path"]
        tenant_base_url = current["tenant_storage_base_url"]
        tenant_options = current["tenant_storage_options"]
        tenant_self_enabled = current["tenant_storage_self_config_enabled"]
        mode = StorageConfigResolver.get_effective_storage_mode(
            tenant_mode, tenant_self_enabled, tenant_driver
        )
        return {
            "tenant_id": tenant_id,
            "effective_mode": mode,
            "tenant_storage_mode": str(tenant_mode),
            "tenant_storage_driver": str(tenant_driver) if tenant_driver else None,
            "tenant_storage_root_path": str(tenant_root_path),
            "tenant_storage_base_url": str(tenant_base_url),
            "tenant_storage_options": mask_storage_options(tenant_options),
            "tenant_storage_self_config_enabled": bool(tenant_self_enabled),
        }

    async def update_tenant_storage_config(
        self, *, data: dict[str, Any], tenant_id: int
    ) -> None:
        patch = {key: value for key, value in data.items() if key in self._STORAGE_KEYS}
        current = await read_storage_settings(
            self._db,
            tenant_id=tenant_id,
            group_code="tenant_storage",
            keys=self._STORAGE_KEYS,
            for_update=True,
        )
        mode = patch.get("tenant_storage_mode", current["tenant_storage_mode"])
        if mode not in ("platform", "admin_override", "custom"):
            raise invalid_storage_parameter()

        same_mode = mode == current["tenant_storage_mode"]
        connection_defaults = {
            "tenant_storage_driver": None,
            "tenant_storage_root_path": "",
            "tenant_storage_base_url": "",
            "tenant_storage_options": {},
        }
        if mode == "admin_override":
            self._prepare_assigned_connection(
                patch, current if same_mode else connection_defaults
            )
        elif same_mode:
            for key in connection_defaults:
                patch.pop(key, None)
        else:
            patch.update(connection_defaults)
        for key, value in patch.items():
            await self._config_service.set_tenant_config(
                tenant_id=tenant_id, key=key, value=value
            )
        await self._db.commit()

    @staticmethod
    def _prepare_assigned_connection(
        patch: dict[str, Any], current: dict[str, Any]
    ) -> None:
        driver = patch.get("tenant_storage_driver", current["tenant_storage_driver"])
        root_path = patch.get(
            "tenant_storage_root_path", current["tenant_storage_root_path"]
        )
        if (
            not isinstance(driver, str)
            or not driver
            or not isinstance(root_path, str)
            or not root_path.strip()
        ):
            raise invalid_storage_parameter()
        if driver == "local":
            raise BusinessException(
                message=_("config.storage.local_not_allowed_for_tenant"),
                code=ErrorCode.INVALID_PARAMETER,
            )

        options_key = "tenant_storage_options"
        domain_key = "tenant_storage_base_url"
        same_driver = driver == current["tenant_storage_driver"]
        if not same_driver:
            patch.setdefault(domain_key, "")
        if options_key in patch or not same_driver:
            options = patch.get(options_key, {})
            if not isinstance(options, dict):
                raise invalid_storage_parameter()
            patch[options_key] = merge_storage_options(
                current[options_key] if same_driver else None,
                options,
            )
        validate_qiniu_storage_options(
            driver,
            patch.get(domain_key, current[domain_key]),
            patch.get(options_key, current[options_key]),
        )

    async def test_tenant_storage_connection(
        self,
        *,
        base_url: str,
        config: dict[str, Any],
        driver: str,
        root_path: str,
        tenant_id: int,
    ) -> dict[str, Any]:
        if driver == "local":
            return build_inline_error_result(
                fallback_message=_("config.storage.local_not_allowed_for_tenant"),
            )
        current = await read_storage_settings(
            self._db,
            tenant_id=tenant_id,
            group_code="tenant_storage",
            keys={
                "tenant_storage_mode",
                "tenant_storage_driver",
                "tenant_storage_options",
            },
        )
        saved = (
            current["tenant_storage_options"]
            if current["tenant_storage_mode"] == "admin_override"
            and current["tenant_storage_driver"] == driver
            else None
        )
        return await StorageConnectionProbeService.test(
            driver=driver,
            root_path=root_path,
            base_url=base_url,
            options=merge_storage_options(saved, config),
        )


__all__ = ["TenantStorageAdminService"]
