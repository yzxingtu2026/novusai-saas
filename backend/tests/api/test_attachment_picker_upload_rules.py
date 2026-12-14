"""Behavioral checks for upload rules returned to admin and user pickers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Request

from app.api.admin.attachments import AdminAttachmentController
from app.api.user.attachments import get_upload_rules
from app.configs.service import ConfigService
from app.services.common.storage_config_resolver import StorageConfigResolver
from app.storage import StorageConfig, storage_manager


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["platform", "user"])
@pytest.mark.parametrize(
    "options,expected",
    [
        ({"is_private": True}, ["private"]),
        ({"is_private": False}, ["public"]),
        ({"is_private": "false"}, []),
    ],
)
async def test_picker_upload_rules_follow_storage_without_leaking_options(
    monkeypatch, scope, options, expected
):
    from importlib import import_module

    plugin = import_module("plugins.qiniu-kodo.backend.driver")
    monkeypatch.setitem(
        storage_manager._drivers, "qiniu-kodo", plugin.KodoStorageDriver
    )
    config = StorageConfig(
        driver="qiniu-kodo",
        root_path="example",
        options={**options, "access_key": "fixture"},
    )
    platform = AsyncMock(return_value=config)
    context = AsyncMock(return_value=("custom", config, True))
    monkeypatch.setattr(StorageConfigResolver, "resolve_platform_config", platform)
    monkeypatch.setattr(StorageConfigResolver, "resolve_context", context)
    limits = AsyncMock(side_effect=[".png", ".exe", 64])
    monkeypatch.setattr(ConfigService, "get_platform_config", limits)
    tenant_values = AsyncMock(return_value="")
    monkeypatch.setattr(ConfigService, "get_tenant_config", tenant_values)
    db = AsyncMock()
    if scope == "platform":
        route = next(
            route
            for route in AdminAttachmentController.get_router().routes
            if route.path == "/attachments/upload-rules"
        )
        request = Request({"type": "http", "method": "GET", "path": route.path})
        request.state.user_permissions = {"attachment:upload_rules"}
        response = await route.endpoint(
            request=request, db=db, current_admin=SimpleNamespace(id=1)
        )
        db.execute.assert_not_awaited()
        tenant_values.assert_not_awaited()
        context.assert_not_awaited()
        platform.assert_awaited_once_with()
    else:
        tenant = SimpleNamespace(
            has_active_plan=True, get_quota_value=lambda _key, _default: 20
        )
        db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: tenant)
        response = await get_upload_rules(
            request=None, db=db, current_user=SimpleNamespace(tenant_id=7)
        )
        context.assert_awaited_once_with(7)
        platform.assert_not_awaited()
    assert response["data"] == {
        "allowed_extensions": ".png",
        "denied_extensions": ".exe",
        "max_file_size_mb": 64 if scope == "platform" else 20,
        "supported_visibilities": expected,
    }
