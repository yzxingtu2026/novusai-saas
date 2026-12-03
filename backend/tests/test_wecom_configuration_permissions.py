"""Tenant owner configuration actions still use effective plan permissions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api import login_provider_management as management


@pytest.mark.asyncio
async def test_tenant_owner_requires_action_permission(monkeypatch):
    check = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(management, "_check_plugin_permission", check)
    owner = SimpleNamespace(id=7, is_owner=True)

    assert not await management._has_config_permission(None, "tenant", owner, 3, "view")
    assert await management._has_config_permission(
        None, "tenant", owner, 3, "configure"
    )
    assert check.await_args_list[0].args[1:5] == (
        "wecom-admin-login",
        "wecom_login_config_tenant:view",
        7,
        "tenant_admin",
    )


@pytest.mark.asyncio
async def test_platform_super_admin_keeps_platform_config_access(monkeypatch):
    check = AsyncMock()
    monkeypatch.setattr(management, "_check_plugin_permission", check)

    assert await management._has_config_permission(
        None, "admin", SimpleNamespace(is_super=True), None, "configure"
    )
    check.assert_not_awaited()
