from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _get_endpoint(path: str, method: str):
    from app.api.admin.plans import AdminPlanController

    router = AdminPlanController.get_router()
    for route in router.routes:
        if getattr(route, "path", None) == path and method in route.methods:
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


@pytest.mark.asyncio
async def test_get_available_permissions_displays_only_assignable_nodes() -> None:
    """Behavioral: keep an eligible operation visible without its unavailable parent."""
    endpoint = _get_endpoint("/plans/available-permissions", "GET")

    db = AsyncMock()
    request = MagicMock()
    admin = SimpleNamespace(id=1)
    raw_permissions = [
        SimpleNamespace(
            id=8,
            code="fixture:read",
            name="Read",
            type="operation",
            resource="fixture",
            parent_id=3,
            sort_order=10,
        ),
    ]

    plan_service = MagicMock()
    plan_service.get_available_permissions = AsyncMock(return_value=raw_permissions)

    with patch(
        "app.api.admin.plans.TenantPlanService",
        return_value=plan_service,
    ):
        response = await endpoint(request, db, admin)

    plan_service.get_available_permissions.assert_awaited_once_with()
    assert response["data"] == [
        {
            "id": 8,
            "code": "fixture:read",
            "name": "Read",
            "type": "operation",
            "resource": "fixture",
            "parent_id": 3,
            "sort_order": 10,
            "children": [],
        }
    ]
