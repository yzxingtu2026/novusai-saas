"""Storage configuration contract with disposable driver and credential fixtures."""

import io
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.configs.definitions import register_all_configs
from app.configs.service import PLATFORM_TENANT_ID
from app.exceptions import BusinessException
from app.services.common.storage_credentials import redact_storage_item
from app.services.system.platform_storage_config_service import (
    PlatformStorageConfigService,
)
from app.services.system.storage_connection_probe_service import (
    StorageConnectionProbeService,
)
from app.services.system.tenant_storage_admin_service import TenantStorageAdminService
from app.services.tenant.tenant_config_workflow_service import (
    TenantConfigWorkflowService,
)
from app.storage import StorageDriver, storage_manager
from app.storage.base import StorageVisibility

_DOMAIN = "https://downloads.example.invalid"
_ACCESS_KEY = "fixture-access"
_SECRET = "fixture-secret"


class ProbeDriver(StorageDriver):
    def __init__(self, config, *, verify_failure=None):
        super().__init__(config)
        self.verify_failure = verify_failure
        self.objects = {}
        self.keys = []
        self.deletes = []

    def get_probe_visibility(self):
        return (
            StorageVisibility.PRIVATE
            if self.config.options.get("is_private")
            else StorageVisibility.PUBLIC
        )

    async def put(
        self,
        path,
        content,
        mime_type=None,
        visibility=StorageVisibility.PRIVATE,
        metadata=None,
    ):
        self.keys.append(path)
        self.objects[path] = (content.read(), mime_type, visibility, metadata)
        self.last_write = self.objects[path]

    async def exists(self, path):
        if path in self.objects:
            if self.verify_failure == "exception":
                raise ValueError(_SECRET)
            if self.verify_failure == "missing":
                return False
        return path in self.objects

    async def get(self, path, *, maximum_bytes):
        assert maximum_bytes == len(self.objects[path][0])
        if self.verify_failure == "download_error":
            raise ValueError(_SECRET)
        if self.verify_failure == "download_mismatch":
            return io.BytesIO(b"wrong content")
        return io.BytesIO(self.objects[path][0])

    async def delete(self, path):
        self.deletes.append(path)
        return self.objects.pop(path, None) is not None


class FixtureSettings:
    def __init__(self, rows):
        self.rows = rows
        self.commit = AsyncMock()

    async def execute(self, statement):
        values = statement.compile().params
        group, tenant, keys = values["code_1"], values["tenant_id_1"], values["key_1"]
        found = self.rows.get((tenant, group), {})
        return SimpleNamespace(
            all=lambda: [
                (key, SimpleNamespace(value=json.dumps(found[key], ensure_ascii=False)))
                for key in keys
                if key in found
            ]
        )


def storage_values(mode):
    return {
        "tenant_storage_mode": mode,
        "tenant_storage_driver": "qiniu-kodo",
        "tenant_storage_root_path": "fixture-bucket",
        "tenant_storage_base_url": _DOMAIN,
        "tenant_storage_self_config_enabled": True,
        "tenant_storage_options": {
            "access_key": _ACCESS_KEY,
            "secret_key": _SECRET,
            "prefix": "previous",
            "is_private": True,
        },
    }


@pytest.mark.parametrize(
    ("is_private", "failure"),
    [
        (False, None),
        (True, None),
        (True, "missing"),
        (True, "exception"),
        (True, "download_error"),
        (True, "download_mismatch"),
    ],
)
async def test_probe_object_visibility_and_exact_cleanup(
    monkeypatch, is_private, failure
):
    drivers = []

    def driver_factory(config):
        driver = ProbeDriver(config, verify_failure=failure)
        drivers.append(driver)
        return driver

    monkeypatch.setattr(storage_manager, "get_driver", driver_factory)
    results = [
        await StorageConnectionProbeService.test(
            driver="qiniu-kodo",
            root_path="fixture-bucket",
            base_url="" if is_private else _DOMAIN,
            options={"is_private": is_private},
        )
        for _ in range(2)
    ]
    assert [result["success"] for result in results] == [failure is None] * 2
    assert _SECRET not in json.dumps(results)
    test_keys = [driver.keys[0] for driver in drivers]
    assert test_keys[0] != test_keys[1]
    assert all(key.startswith(".novusai-test/") for key in test_keys)
    for driver in drivers:
        assert driver.last_write[0].startswith(b"NovusAI storage connection test\n")
        assert len(driver.last_write[0].splitlines()[1]) == 32
        assert driver.last_write[1:] == (
            "text/plain",
            StorageVisibility.PRIVATE if is_private else StorageVisibility.PUBLIC,
            None,
        )
        assert driver.deletes == driver.keys
        assert driver.objects == {}


@pytest.mark.parametrize(
    "draft",
    [
        {"prefix": "new"},
        {"is_private": False, "secret_key": "", "access_key": "****"},
    ],
)
async def test_enterprise_storage_round_trip_keeps_credentials(monkeypatch, draft):
    rows = {(10, "tenant_storage"): storage_values("custom")}
    state = FixtureSettings(rows)
    service = TenantConfigWorkflowService(state)
    monkeypatch.setattr(service, "_require_storage_driver", AsyncMock())

    async def persist(*, tenant_id, key, value):
        rows[(tenant_id, "tenant_storage")][key] = value

    monkeypatch.setattr(service._config_service, "set_tenant_config", persist)
    monkeypatch.setattr(
        service._config_service,
        "get_platform_config",
        AsyncMock(return_value=["qiniu-kodo", "tencent-cos"]),
    )
    monkeypatch.setattr(
        service._config_service,
        "get_tenant_config",
        AsyncMock(
            side_effect=lambda tenant_id, key, default=None: rows[
                (tenant_id, "tenant_storage")
            ].get(key, default)
        ),
    )
    call = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(StorageConnectionProbeService, "test", call)

    await service.save_storage_config(
        tenant_id=10,
        data={"tenant_storage_options": draft},
    )
    await service.test_storage_connection(
        tenant_id=10,
        driver="qiniu-kodo",
        root_path="fixture-bucket",
        base_url=_DOMAIN,
        config={},
    )
    actual = rows[(10, "tenant_storage")]["tenant_storage_options"]
    assert actual == {
        "access_key": _ACCESS_KEY,
        "secret_key": _SECRET,
        "prefix": draft.get("prefix", "previous"),
        "is_private": draft.get("is_private", True),
    }
    assert call.await_args.kwargs["options"] == actual
    status = await service.get_storage_status(10)
    assert status["tenant_storage_options"] == {
        **actual,
        "access_key": "****",
        "secret_key": "****",
    }
    state.commit.assert_awaited_once()


@pytest.mark.parametrize(
    ("base_url", "is_private", "accepted"),
    [
        ("", True, True),
        ("", False, False),
        ("http://download.example.com", True, False),
        ("http://download.example.com", False, False),
        (_DOMAIN, "private", False),
        ("https://fixture.kodo.cn-south-1.qiniucloud.net", True, False),
        (_DOMAIN, False, True),
    ],
)
async def test_enterprise_qiniu_origin_form_save(
    monkeypatch, base_url, is_private, accepted
):
    register_all_configs()
    rows = {(10, "tenant_storage"): storage_values("custom")}
    state = FixtureSettings(rows)
    service = TenantConfigWorkflowService(state)
    monkeypatch.setattr(service, "_require_storage_driver", AsyncMock())

    async def persist(*, tenant_id, key, value):
        rows[(tenant_id, "tenant_storage")][key] = value

    monkeypatch.setattr(service._config_service, "set_tenant_config", persist)
    monkeypatch.setattr(
        service._config_service,
        "get_platform_config",
        AsyncMock(return_value=["qiniu-kodo"]),
    )
    data = {
        "tenant_storage_base_url": base_url,
        "tenant_storage_options": {"is_private": is_private},
    }
    if not accepted:
        with pytest.raises(BusinessException):
            await service.save_storage_config(tenant_id=10, data=data)
        state.commit.assert_not_called()
        assert rows[(10, "tenant_storage")]["tenant_storage_base_url"] == _DOMAIN
        return

    await service.save_storage_config(tenant_id=10, data=data)
    state.commit.assert_awaited_once()
    saved = rows[(10, "tenant_storage")]
    assert saved["tenant_storage_base_url"] == base_url
    assert saved["tenant_storage_options"] == {
        "access_key": _ACCESS_KEY,
        "secret_key": _SECRET,
        "prefix": "previous",
        "is_private": is_private,
    }


async def test_three_probe_scopes_do_not_reuse_another_scope(monkeypatch):
    rows = {
        (10, "tenant_storage"): storage_values("custom"),
        (11, "tenant_storage"): storage_values("admin_override"),
        (PLATFORM_TENANT_ID, "platform_storage"): {
            "platform_storage_driver": "qiniu-kodo",
            "platform_storage_options": {
                "access_key": "platform-access",
                "secret_key": "platform-secret",
            },
        },
    }
    state = FixtureSettings(rows)
    tenant = TenantConfigWorkflowService(state)
    monkeypatch.setattr(tenant, "_require_storage_driver", AsyncMock())
    admin = TenantStorageAdminService(state)
    platform = PlatformStorageConfigService(state)
    monkeypatch.setattr(
        tenant._config_service,
        "get_platform_config",
        AsyncMock(return_value=["qiniu-kodo", "tencent-cos"]),
    )
    call = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(StorageConnectionProbeService, "test", call)
    arguments = {
        "base_url": _DOMAIN,
        "driver": "qiniu-kodo",
        "root_path": "fixture-bucket",
    }
    await tenant.test_storage_connection(tenant_id=10, config={}, **arguments)
    await tenant.test_storage_connection(tenant_id=11, config={}, **arguments)
    await admin.test_tenant_storage_connection(tenant_id=10, config={}, **arguments)
    await admin.test_tenant_storage_connection(tenant_id=11, config={}, **arguments)
    await platform.test_connection(options={}, **arguments)
    await platform.test_connection(options={}, **{**arguments, "driver": "tencent-cos"})
    assert [
        call.kwargs["options"].get("access_key") for call in call.await_args_list
    ] == [
        _ACCESS_KEY,
        None,
        None,
        _ACCESS_KEY,
        "platform-access",
        None,
    ]


async def test_tenant_group_rejects_self_grant_and_preserves_scoped_option_rules(
    monkeypatch,
):
    register_all_configs()
    state = FixtureSettings({(10, "tenant_storage"): storage_values("custom")})
    service = TenantConfigWorkflowService(state)
    monkeypatch.setattr(service, "_require_storage_driver", AsyncMock())
    monkeypatch.setattr(
        service._config_service,
        "get_platform_config",
        AsyncMock(return_value=["qiniu-kodo"]),
    )
    monkeypatch.setattr(service._config_service, "set_tenant_config", AsyncMock())
    with pytest.raises(BusinessException):
        await service.update_group_configs(
            configs={"tenant_storage_self_config_enabled": True},
            group_code="tenant_storage",
            tenant_id=10,
        )
    with pytest.raises(BusinessException):
        await service.update_group_configs(
            configs={"tenant_storage_base_url": "https://s3.cn-east-1.qiniucs.com"},
            group_code="tenant_storage",
            tenant_id=10,
        )
    service._config_service.set_tenant_config.assert_not_awaited()
    state.commit.assert_not_awaited()


@pytest.mark.parametrize(
    "storage_key", ["platform_storage_options", "tenant_storage_options"]
)
def test_storage_group_parent_and_child_projection_remove_credential_values(
    storage_key,
):
    source = {
        "key": storage_key,
        "value": {
            "access_key": _ACCESS_KEY,
            "is_private": False,
            "nested": {"token": _SECRET},
        },
        "children": [
            {
                "key": "storage_options.key",
                "value_path": "access_key",
                "value": _ACCESS_KEY,
            }
        ],
    }
    original = deepcopy(source)
    redacted = redact_storage_item(source)
    assert source == original
    assert redacted["value"] == {
        "access_key": "****",
        "is_private": False,
        "nested": {"token": "****"},
    }
    assert redacted["children"][0]["value"] == "****"


async def test_platform_driver_switch_drops_the_previous_provider_download_domain():
    draft = {"access_key": "new-access", "secret_key": "new-secret", "is_private": True}
    state = FixtureSettings(
        {
            (PLATFORM_TENANT_ID, "platform_storage"): {
                "platform_storage_driver": "s3",
                "platform_storage_base_url": "https://s3.cn-east-1.qiniucs.com",
                "platform_storage_options": {"prefix": "previous"},
            }
        }
    )
    received = await PlatformStorageConfigService(state).prepare_update(
        {"platform_storage_driver": "qiniu-kodo", "platform_storage_options": draft}
    )
    assert received == {
        "platform_storage_driver": "qiniu-kodo",
        "platform_storage_base_url": "",
        "platform_storage_options": draft,
    }


async def test_tenant_driver_switch_drops_the_previous_provider_download_domain(
    monkeypatch,
):
    register_all_configs()
    saved = {
        **storage_values("custom"),
        "tenant_storage_driver": "s3",
        "tenant_storage_base_url": "https://s3.cn-east-1.qiniucs.com",
        "tenant_storage_options": {"prefix": "previous"},
    }
    state = FixtureSettings({(10, "tenant_storage"): saved})
    service = TenantConfigWorkflowService(state)
    monkeypatch.setattr(service, "_require_storage_driver", AsyncMock())
    write = AsyncMock()
    monkeypatch.setattr(service._config_service, "set_tenant_config", write)
    draft = {"access_key": "new-access", "secret_key": "new-secret", "is_private": True}

    await service.save_storage_config(
        tenant_id=10,
        data={"tenant_storage_driver": "qiniu-kodo", "tenant_storage_options": draft},
    )

    assert {
        call.kwargs["key"]: call.kwargs["value"] for call in write.await_args_list
    } == {
        "tenant_storage_mode": "custom",
        "tenant_storage_driver": "qiniu-kodo",
        "tenant_storage_base_url": "",
        "tenant_storage_options": draft,
    }
    state.commit.assert_awaited_once()


async def test_platform_resaving_custom_mode_preserves_company_owned_connection(
    monkeypatch,
):
    register_all_configs()
    original = storage_values("custom")
    state = FixtureSettings({(10, "tenant_storage"): original})
    service = TenantStorageAdminService(state)
    write = AsyncMock()
    monkeypatch.setattr(service._config_service, "set_tenant_config", write)

    await service.update_tenant_storage_config(
        tenant_id=10,
        data={
            "tenant_storage_mode": "custom",
            "tenant_storage_self_config_enabled": True,
            "tenant_storage_driver": None,
            "tenant_storage_root_path": "",
            "tenant_storage_base_url": "",
            "tenant_storage_options": {},
        },
    )

    assert {
        call.kwargs["key"]: call.kwargs["value"] for call in write.await_args_list
    } == {
        "tenant_storage_mode": "custom",
        "tenant_storage_self_config_enabled": True,
    }
    state.commit.assert_awaited_once()
    assert (
        original["tenant_storage_options"]
        == storage_values("custom")["tenant_storage_options"]
    )


async def test_platform_assignment_requires_its_own_connection_from_custom_mode(
    monkeypatch,
):
    register_all_configs()
    state = FixtureSettings({(10, "tenant_storage"): storage_values("custom")})
    service = TenantStorageAdminService(state)
    write = AsyncMock()
    monkeypatch.setattr(service._config_service, "set_tenant_config", write)
    with pytest.raises(BusinessException):
        await service.update_tenant_storage_config(
            tenant_id=10,
            data={"tenant_storage_mode": "admin_override"},
        )
    write.assert_not_awaited()
    state.commit.assert_not_awaited()

    draft = {
        "access_key": "override-access",
        "secret_key": "override-secret",
        "is_private": True,
    }
    await service.update_tenant_storage_config(
        tenant_id=10,
        data={
            "tenant_storage_mode": "admin_override",
            "tenant_storage_driver": "qiniu-kodo",
            "tenant_storage_root_path": "override-bucket",
            "tenant_storage_options": draft,
        },
    )
    assert {
        call.kwargs["key"]: call.kwargs["value"] for call in write.await_args_list
    } == {
        "tenant_storage_mode": "admin_override",
        "tenant_storage_driver": "qiniu-kodo",
        "tenant_storage_root_path": "override-bucket",
        "tenant_storage_base_url": "",
        "tenant_storage_options": draft,
    }
