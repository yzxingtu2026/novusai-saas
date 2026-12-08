"""Behavioral coverage for tenant storage selection in a cold process."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.exceptions import BusinessException
from app.plugins.runtime_registration import ensure_enabled_storage_driver_registered
from app.services.system.plugin_read_model_service import PluginReadModelService
from app.services.tenant.tenant_config_workflow_service import (
    TenantConfigWorkflowService,
)
from app.storage import storage_manager
from app.storage.drivers.local import LocalStorageDriver


class QiniuDriver:
    name = "qiniu-kodo"
    display_name = "Qiniu Kodo"
    config_schema = None


def _known(status="enabled"):
    return [
        {
            "name": "qiniu-kodo",
            "display_name": "Qiniu Kodo",
            "plugin_name": "qiniu-kodo",
            "plugin_status": status,
        }
    ]


@pytest.mark.asyncio
async def test_cold_enabled_qiniu_is_restored_only_with_register_only(monkeypatch):
    monkeypatch.setattr(storage_manager, "_drivers", {"local": LocalStorageDriver})
    monkeypatch.setattr(
        PluginReadModelService,
        "get_known_storage_drivers",
        AsyncMock(return_value=_known()),
    )

    async def restore(_db, **kwargs):
        assert kwargs == {
            "run_heavy": False,
            "mutate_db_status": False,
            "plugin_names": ["qiniu-kodo"],
        }
        storage_manager.register_driver(QiniuDriver)
        return {"restored": 1, "failed": 0, "total": 1}

    monkeypatch.setattr("app.plugins.startup.restore_enabled_plugins", restore)
    service = TenantConfigWorkflowService.__new__(TenantConfigWorkflowService)
    service._db = object()
    service._config_service = SimpleNamespace(
        get_platform_config=AsyncMock(return_value=["qiniu-kodo"])
    )

    drivers = await service.list_storage_drivers()
    assert len(drivers) == 1 and drivers[0]["is_available"] is True
    await service._require_storage_driver("qiniu-kodo")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,allowed", [("disabled", ["qiniu-kodo"]), ("enabled", [])]
)
async def test_disabled_or_excluded_qiniu_cannot_be_selected_even_when_registered(
    monkeypatch,
    status,
    allowed,
):
    monkeypatch.setattr(
        storage_manager,
        "_drivers",
        {
            "local": LocalStorageDriver,
            "qiniu-kodo": QiniuDriver,
        },
    )
    monkeypatch.setattr(
        PluginReadModelService,
        "get_known_storage_drivers",
        AsyncMock(return_value=_known(status)),
    )
    restore = AsyncMock()
    monkeypatch.setattr("app.plugins.startup.restore_enabled_plugins", restore)
    service = TenantConfigWorkflowService.__new__(TenantConfigWorkflowService)
    service._db = object()
    service._config_service = SimpleNamespace(
        get_platform_config=AsyncMock(return_value=allowed)
    )

    with pytest.raises(BusinessException):
        await service._require_storage_driver("qiniu-kodo")
    assert not any(d["is_available"] for d in await service.list_storage_drivers())
    restore.assert_not_awaited()


@pytest.mark.asyncio
async def test_disabled_qiniu_is_not_restored(monkeypatch):
    monkeypatch.setattr(storage_manager, "_drivers", {"local": LocalStorageDriver})
    monkeypatch.setattr(
        PluginReadModelService,
        "get_known_storage_drivers",
        AsyncMock(return_value=_known("disabled")),
    )
    restore = AsyncMock()
    monkeypatch.setattr("app.plugins.startup.restore_enabled_plugins", restore)

    assert (
        await ensure_enabled_storage_driver_registered(object(), "qiniu-kodo") is False
    )
    restore.assert_not_awaited()
