"""Isolated request matrix for platform plugin operations."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.api.admin.plugins import AdminPluginController
from app.core.deps import get_current_admin, get_db

OPERATIONS = (
    ("post", "/plugins/7/enable", None, "plugin:enable", "enable_plugin"),
    ("post", "/plugins/7/disable", None, "plugin:disable", "disable_plugin"),
    (
        "post",
        "/plugins/7/tenants",
        {"tenant_ids": [11, 12]},
        "plugin:assign_tenants",
        "assign_tenants",
    ),
    (
        "delete",
        "/plugins/7/tenants/11",
        None,
        "plugin:unassign_tenant",
        "unassign_tenant",
    ),
    (
        "put",
        "/plugins/7/capabilities",
        {"capabilities": ["demo.search"]},
        "plugin:capabilities",
        "update_capabilities",
    ),
)


@pytest.mark.parametrize(
    ("method", "path", "body", "permission", "service_method"),
    OPERATIONS,
    ids=("enable", "disable", "assign", "unassign", "capabilities"),
)
@pytest.mark.parametrize("role", ("allowed", "other", "wecom_only", "anonymous"))
def test_plugin_operation_requires_its_own_permission(
    monkeypatch, method, path, body, permission, service_method, role
) -> None:
    monkeypatch.setattr(AdminPluginController, "_instance", None)
    monkeypatch.setattr(AdminPluginController, "_router", None)

    workflow = SimpleNamespace(
        enable_plugin=AsyncMock(),
        disable_plugin=AsyncMock(),
    )
    service = SimpleNamespace(
        assign_tenants=AsyncMock(return_value=2),
        unassign_tenant=AsyncMock(),
        update_capabilities=AsyncMock(),
    )
    monkeypatch.setattr(
        AdminPluginController, "get_workflow_service", lambda *_: workflow
    )
    monkeypatch.setattr(AdminPluginController, "get_service", lambda *_: service)

    app = FastAPI()

    synthetic_roles = {
        "allowed": {permission},
        "other": {"plugin:view"},
        "wecom_only": {"plugin.wecom-admin-login.wecom_login_config:view"},
    }

    @app.middleware("http")
    async def role_permissions(request: Request, call_next):
        token = request.headers.get("authorization")
        role_name = token.removeprefix("Bearer ") if token else "anonymous"
        request.state.user_permissions = synthetic_roles.get(role_name, set())
        return await call_next(request)

    async def current_admin(request: Request):
        if "authorization" not in request.headers:
            raise HTTPException(401, "Missing credentials")
        return SimpleNamespace(id=23, is_active=True, is_super=False)

    app.dependency_overrides[get_current_admin] = current_admin
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.include_router(AdminPluginController.get_router())

    headers = {} if role == "anonymous" else {"Authorization": f"Bearer {role}"}
    with TestClient(app) as client:
        response = client.request(method, path, json=body, headers=headers)

    operation = getattr(
        workflow if service_method in {"enable_plugin", "disable_plugin"} else service,
        service_method,
    )
    if role == "allowed":
        assert response.status_code == 200, response.text
        assert response.json()["code"] == 0
        if service_method == "assign_tenants":
            assert response.json()["data"] == {"assigned": 2}
            operation.assert_awaited_once_with(7, [11, 12])
        elif service_method == "unassign_tenant":
            operation.assert_awaited_once_with(7, 11)
        elif service_method == "update_capabilities":
            operation.assert_awaited_once_with(7, ["demo.search"])
        elif service_method == "enable_plugin":
            operation.assert_awaited_once_with(
                plugin_id=7, admin_id=23, menu_overrides=None
            )
        else:
            operation.assert_awaited_once_with(plugin_id=7, admin_id=23, force=False)
    else:
        assert response.status_code == (401 if role == "anonymous" else 403)
        operation.assert_not_awaited()
