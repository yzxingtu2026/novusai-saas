"""Behavioral coverage for tenant storage selection in a cold process."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.configs import service as config_service_module
from app.configs.service import ConfigService
from app.core.i18n import _
from app.enums.error_code import ErrorCode
from app.exceptions import BusinessException
from app.plugins.runtime_registration import (
    ensure_enabled_storage_driver_runtime_registered,
)
from app.services.common.storage_config_resolver import (
    StorageConfigResolver,
    merge_attachment_storage_snapshot,
)
from app.services.system.plugin_read_model_service import PluginReadModelService
from app.services.tenant.tenant_config_workflow_service import (
    TenantConfigWorkflowService,
)
from app.storage import storage_manager
from app.storage.base import StorageConfig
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
    known = AsyncMock(return_value=_known())
    monkeypatch.setattr(PluginReadModelService, "get_known_storage_drivers", known)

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
    known.assert_awaited_once()
    await service._require_storage_driver("qiniu-kodo")
    assert known.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "allowed"),
    [
        ("disabled", ["qiniu-kodo"]),
        ("enabled", []),
        ("enabled", "qiniu-kodo"),
        ("enabled", {"qiniu-kodo": True}),
    ],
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

    await ensure_enabled_storage_driver_runtime_registered(
        object(), drivers=_known("disabled")
    )
    assert not storage_manager.has_driver("qiniu-kodo")
    restore.assert_not_awaited()


@pytest.mark.asyncio
async def test_historical_manifests_do_not_hide_valid_registered_drivers():
    valid = {
        "extensions": {
            "storage_drivers": [
                None,
                {"code": 12},
                {"code": "qiniu-kodo", "display_name": {"en": "Qiniu Kodo"}},
            ]
        }
    }
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                all=lambda: [
                    ("bad-manifest", "enabled", ["old"]),
                    ("bad-extensions", "enabled", {"extensions": None}),
                    ("bad-drivers", "enabled", {"extensions": {"storage_drivers": {}}}),
                    ("qiniu-kodo", "enabled", valid),
                ]
            )
        )
    )
    assert await PluginReadModelService(db).get_known_storage_drivers() == [
        {**_known()[0], "display_name": "Qiniu Kodo"}
    ]
    db.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_hot_attachment_driver_does_not_query_plugin_inventory(monkeypatch):
    monkeypatch.setattr(
        storage_manager,
        "_drivers",
        {"local": LocalStorageDriver, "qiniu-kodo": QiniuDriver},
    )
    db = SimpleNamespace(execute=AsyncMock())
    resolver = StorageConfigResolver(db)

    await resolver._check_driver_available(
        StorageConfig(driver="qiniu-kodo", root_path="fixture")
    )
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_platform_storage_allowlist_can_refresh_an_existing_worker_cache(
    monkeypatch,
):
    query_results = [
        SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [71])),
        SimpleNamespace(
            scalar_one_or_none=lambda: SimpleNamespace(value='["qiniu-kodo"]')
        ),
        SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [72])),
        SimpleNamespace(scalar_one_or_none=lambda: SimpleNamespace(value="[]")),
    ]
    db = SimpleNamespace(execute=AsyncMock(side_effect=query_results))
    service = ConfigService(db)
    monkeypatch.setattr(config_service_module, "_config_id_cache", {})
    monkeypatch.setattr(config_service_module, "_config_value_cache", {})

    field = "platform_storage_allowed_custom_drivers"
    assert await service.get_platform_config(field) == ["qiniu-kodo"]
    assert await service.get_platform_config(field) == ["qiniu-kodo"]
    assert db.execute.await_count == 2

    assert await service.get_platform_config(field, refresh=True) == []
    assert db.execute.await_count == 4
    (statement,) = db.execute.await_args.args
    assert statement.get_execution_options()["populate_existing"] is True
    assert statement.compile().params["config_id_1"] == 72
    assert await service.get_platform_config(field) == []


@pytest.mark.asyncio
async def test_configured_but_unavailable_driver_raises_business_error(monkeypatch):
    monkeypatch.setattr(storage_manager, "_drivers", {"local": LocalStorageDriver})
    monkeypatch.setattr(
        PluginReadModelService,
        "get_known_storage_drivers",
        AsyncMock(return_value=_known("disabled")),
    )
    resolver = StorageConfigResolver(SimpleNamespace())
    monkeypatch.setattr(
        resolver,
        "resolve_tenant_config",
        AsyncMock(return_value=StorageConfig(driver="qiniu-kodo", root_path="fixture")),
    )

    with pytest.raises(BusinessException) as exc:
        await resolver.resolve_config("custom", tenant_id=3)

    assert exc.value.status_code == 422
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert exc.value.message == _("config.storage.driver_not_available")


@pytest.mark.asyncio
@pytest.mark.parametrize("read_record", [False, True], ids=["driver", "record"])
async def test_attachment_matched_to_unavailable_driver_does_not_fall_back(
    monkeypatch, read_record
):
    monkeypatch.setattr(storage_manager, "_drivers", {"local": LocalStorageDriver})
    monkeypatch.setattr(
        PluginReadModelService,
        "get_known_storage_drivers",
        AsyncMock(return_value=_known("disabled")),
    )
    tenant_config = StorageConfig(driver="qiniu-kodo", root_path="tenant-fixture")
    attachment = SimpleNamespace(
        tenant_id=3,
        driver="qiniu-kodo",
        path="objects/fixture.png",
        meta=merge_attachment_storage_snapshot(None, tenant_config, "tenant"),
    )
    resolver = StorageConfigResolver(SimpleNamespace())
    tenant_lookup = AsyncMock(return_value=tenant_config)
    platform_lookup = AsyncMock(
        return_value=StorageConfig(driver="local", root_path="platform-fixture")
    )
    monkeypatch.setattr(resolver, "get_storage_mode", AsyncMock(return_value="custom"))
    monkeypatch.setattr(resolver, "resolve_tenant_config", tenant_lookup)
    monkeypatch.setattr(resolver, "resolve_platform_config", platform_lookup)

    with pytest.raises(BusinessException) as exc:
        if read_record:
            await resolver.resolve_for_attachment_record(attachment)
        else:
            await resolver.resolve_for_attachment(
                attachment.driver, attachment.tenant_id
            )

    assert exc.value.status_code == 422
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert exc.value.message == _("config.storage.driver_not_available")
    tenant_lookup.assert_awaited_once_with(attachment.tenant_id)
    platform_lookup.assert_not_awaited()
