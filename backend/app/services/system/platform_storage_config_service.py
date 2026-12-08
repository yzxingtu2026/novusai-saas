"""Platform storage settings and connection probe."""

from typing import Any

from app.configs.service import PLATFORM_TENANT_ID
from app.services.common.storage_credentials import (
    invalid_storage_parameter,
    merge_storage_options,
    read_storage_settings,
    validate_qiniu_storage_options,
)
from app.services.system.storage_connection_probe_service import (
    StorageConnectionProbeService,
)

_GROUP = "platform_storage"
_DRIVER = "platform_storage_driver"
_OPTIONS = "platform_storage_options"
_BASE_URL = "platform_storage_base_url"
_KEYS = {_DRIVER, _OPTIONS, _BASE_URL}


class PlatformStorageConfigService:
    def __init__(self, db) -> None:
        self._db = db

    async def prepare_update(self, data: dict[str, Any]) -> dict[str, Any]:
        if not _KEYS.intersection(data):
            return data
        current = await self._read(for_update=True)
        driver = data.get(_DRIVER, current[_DRIVER])
        same_driver = driver == current[_DRIVER]
        supplied = data.get(_OPTIONS, {})
        if not isinstance(supplied, dict):
            raise invalid_storage_parameter()
        options = merge_storage_options(
            current[_OPTIONS] if same_driver else None,
            supplied,
        )
        prepared = dict(data)
        if not same_driver:
            prepared.setdefault(_BASE_URL, "")
        validate_qiniu_storage_options(
            driver, prepared.get(_BASE_URL, current[_BASE_URL]), options
        )
        if _OPTIONS in prepared or not same_driver:
            prepared[_OPTIONS] = options
        return prepared

    async def test_connection(
        self, *, driver: str, root_path: str, base_url: str, options: dict[str, Any]
    ) -> dict[str, Any]:
        current = await self._read()
        saved = current[_OPTIONS] if current[_DRIVER] == driver else None
        return await StorageConnectionProbeService.test(
            driver=driver,
            root_path=root_path,
            base_url=base_url,
            options=merge_storage_options(saved, options),
        )

    async def _read(self, *, for_update: bool = False) -> dict[str, Any]:
        return await read_storage_settings(
            self._db,
            tenant_id=PLATFORM_TENANT_ID,
            group_code=_GROUP,
            keys=_KEYS,
            for_update=for_update,
        )
