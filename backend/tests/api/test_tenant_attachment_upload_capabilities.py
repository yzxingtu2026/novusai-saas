from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.tenant.attachments import TenantAttachmentController
from app.core.deps import get_current_active_tenant_admin, get_db
from app.services.common.storage_config_resolver import StorageConfigResolver


@pytest.mark.asyncio
@pytest.mark.parametrize("visibilities", [["private"], ["public"], []])
async def test_upload_capabilities_route_returns_only_safe_choices(
    monkeypatch, visibilities
):
    app = FastAPI()

    @app.middleware("http")
    async def permissions(request, call_next):
        request.state.user_permissions = {"*"}
        return await call_next(request)

    app.include_router(TenantAttachmentController.get_router())

    async def override_db():
        yield object()

    async def override_identity():
        return SimpleNamespace(id=1, tenant_id=42, is_active=True, is_super=True)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_active_tenant_admin] = override_identity
    get_choices = AsyncMock(return_value=("qiniu-kodo", visibilities))
    monkeypatch.setattr(StorageConfigResolver, "get_upload_visibilities", get_choices)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/attachments/upload-capabilities")

    assert response.status_code == 200
    assert response.json()["data"] == {
        "driver": "qiniu-kodo",
        "visibilities": visibilities,
    }
    get_choices.assert_awaited_once_with(42)
