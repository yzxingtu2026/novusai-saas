"""Scoped storage credential updates and API redaction."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.configs.registry import config_registry
from app.configs.service import ConfigService
from app.core.i18n import _
from app.enums.error_code import ErrorCode
from app.exceptions import BusinessException
from app.models.system.config import SystemConfig, SystemConfigGroup, SystemConfigValue
from app.storage.qiniu_download_domain import (
    qiniu_download_url_error,
    uses_qiniu_managed_origin,
)

_MASK = "****"
_SECRET_WORDS = ("credential", "key", "password", "secret", "token")


def invalid_storage_parameter() -> BusinessException:
    return BusinessException(
        message=_("error.common.invalid_parameter"),
        code=ErrorCode.INVALID_PARAMETER,
    )


def validate_qiniu_storage_options(
    driver: object, base_url: object, options: Any
) -> None:
    if driver != "qiniu-kodo":
        return
    credentials = options if isinstance(options, dict) else {}
    if not uses_qiniu_managed_origin(
        base_url, is_private=credentials.get("is_private")
    ) and (reason := qiniu_download_url_error(base_url)):
        raise BusinessException(
            message=_(f"config.storage.{reason}"),
            code=ErrorCode.INVALID_PARAMETER,
        )
    if not all(
        isinstance(credentials.get(key), str) and credentials[key].strip()
        for key in ("access_key", "secret_key")
    ):
        raise BusinessException(
            message=_("config.storage.qiniu_credentials_required"),
            code=ErrorCode.INVALID_PARAMETER,
        )


def _is_secret(key: str) -> bool:
    return any(word in key.lower() for word in _SECRET_WORDS)


def _mask_value(value: Any, *, sensitive: bool = False) -> Any:
    if sensitive:
        return _MASK if value is not None and value != "" else value
    if isinstance(value, dict):
        return {
            key: _mask_value(item, sensitive=_is_secret(key))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_value(item) for item in value]
    return value


def mask_storage_options(options: Any) -> dict[str, Any]:
    return _mask_value(options) if isinstance(options, dict) else {}


def redact_storage_item(config: dict[str, Any]) -> dict[str, Any]:
    """Mask fields on both the parent config and its individual form items."""
    result = dict(config)
    value_path = config.get("value_path", "")
    sensitive = config.get("value_type") == "password" or _is_secret(value_path)
    if (
        config["key"] in {"platform_storage_options", "tenant_storage_options"}
        or value_path
    ):
        for field in ("value", "default_value"):
            result[field] = _mask_value(config.get(field), sensitive=sensitive)
    result["children"] = [
        redact_storage_item(child) for child in config.get("children", [])
    ]
    return result


def merge_storage_options(saved: Any, updates: dict[str, Any]) -> dict[str, Any]:
    """Patch options using only credentials already selected by the owning scope."""

    def merge(previous: Any, supplied: Any, *, sensitive: bool = False) -> Any:
        if sensitive:
            if supplied == _MASK:
                if previous is None or previous == "":
                    raise invalid_storage_parameter()
                return previous
            if supplied is None or (isinstance(supplied, str) and not supplied.strip()):
                return previous
        if isinstance(supplied, dict):
            result = dict(previous) if isinstance(previous, dict) else {}
            for key, value in supplied.items():
                secret = sensitive or _is_secret(key)
                if secret and (
                    value is None or (isinstance(value, str) and not value.strip())
                ):
                    continue
                result[key] = merge(result.get(key), value, sensitive=secret)
            return result
        if isinstance(supplied, list):
            old = previous if isinstance(previous, list) else []
            return [
                merge(
                    old[index] if index < len(old) else None, item, sensitive=sensitive
                )
                for index, item in enumerate(supplied)
            ]
        return supplied

    return merge(saved, updates)


async def read_storage_settings(
    db,
    *,
    tenant_id: int,
    group_code: str,
    keys: set[str],
    for_update: bool = False,
) -> dict[str, Any]:
    """Read the configuration as a snapshot, locking existing rows for patches."""
    statement = (
        select(SystemConfig.key, SystemConfigValue)
        .select_from(SystemConfigValue)
        .join(SystemConfig, SystemConfig.id == SystemConfigValue.config_id)
        .join(SystemConfigGroup, SystemConfigGroup.id == SystemConfig.group_id)
        .where(
            SystemConfigGroup.code == group_code,
            SystemConfigGroup.is_deleted.is_(False),
            SystemConfig.key.in_(keys),
            SystemConfig.is_deleted.is_(False),
            SystemConfigValue.tenant_id == tenant_id,
            SystemConfigValue.is_deleted.is_(False),
        )
        .order_by(SystemConfigValue.id)
        .execution_options(populate_existing=True)
    )
    if for_update:
        statement = statement.with_for_update(of=SystemConfigValue)
    rows = await db.execute(statement)
    config_service = ConfigService(db)
    values = {
        key: config_service._deserialize_value(row.value)
        for key, row in rows.all()
        if row.value is not None
    }
    for key in keys - values.keys():
        meta = config_registry.get_config(group_code, key)
        values[key] = meta.default_value if meta else None
    return values
