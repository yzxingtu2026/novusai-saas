"""Shared API helper regression tests. / 共享 API 辅助。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.shared._attachment_helpers import (
    normalize_attachment_hash,
    resolve_attachment_upload_rules,
)
from app.api.shared._kb_helpers import (
    build_content_hash,
    build_document_progress_payload,
    build_qa_content,
    create_url_import_documents,
    resolve_document_type,
)
from app.exceptions import BusinessException
from app.plugins.module_loader import load_plugin_module
from app.services.common.storage_config_resolver import StorageConfigResolver
from app.storage import StorageConfig, storage_manager


def test_normalize_attachment_hash_strips_sha256_prefix() -> None:
    assert normalize_attachment_hash("sha256:abcd") == "abcd"
    assert normalize_attachment_hash("plain") == "plain"


@pytest.mark.asyncio
async def test_resolve_attachment_upload_rules_falls_back_to_platform() -> None:
    config_service = AsyncMock()
    config_service.get_tenant_config = AsyncMock(side_effect=["", ""])
    config_service.get_platform_config = AsyncMock(
        side_effect=[".png,.jpg", ".exe", 64],
    )

    rules = await resolve_attachment_upload_rules(config_service, tenant_id=7)

    assert rules == {
        "allowed_extensions": ".png,.jpg",
        "denied_extensions": ".exe",
        "max_file_size_mb": 64,
    }


@pytest.mark.asyncio
async def test_resolve_attachment_upload_rules_applies_plan_file_limit() -> None:
    from app.models.tenant.tenant import Tenant
    from app.models.tenant.tenant_plan import TenantPlan

    class _Result:
        def scalar_one_or_none(self):
            plan = TenantPlan(
                id=9,
                code="limited",
                name="Limited",
                is_active=True,
                quota={"max_file_size_mb": 20},
            )
            tenant = Tenant(
                id=7,
                name="Tenant",
                code="tenant",
                is_active=True,
                plan_id=9,
            )
            tenant.tenant_plan = plan
            return tenant

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_Result())
    config_service = AsyncMock()
    config_service.get_tenant_config = AsyncMock(side_effect=["", ""])
    config_service.get_platform_config = AsyncMock(
        side_effect=[".png,.jpg", ".exe", 64],
    )

    rules = await resolve_attachment_upload_rules(
        config_service,
        db=db,
        tenant_id=7,
    )

    assert rules == {
        "allowed_extensions": ".png,.jpg",
        "denied_extensions": ".exe",
        "max_file_size_mb": 20,
    }


@pytest.mark.asyncio
async def test_resolve_attachment_upload_rules_blocks_inactive_plan() -> None:
    from app.models.tenant.tenant import Tenant
    from app.models.tenant.tenant_plan import TenantPlan

    class _Result:
        def scalar_one_or_none(self):
            plan = TenantPlan(
                id=9,
                code="inactive",
                name="Inactive",
                is_active=False,
                quota={"max_file_size_mb": 20},
            )
            tenant = Tenant(
                id=7,
                name="Tenant",
                code="tenant",
                is_active=True,
                plan_id=9,
            )
            tenant.tenant_plan = plan
            return tenant

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_Result())
    config_service = AsyncMock()
    config_service.get_tenant_config = AsyncMock(side_effect=["", ""])
    config_service.get_platform_config = AsyncMock(
        side_effect=[".png,.jpg", ".exe", 64],
    )

    rules = await resolve_attachment_upload_rules(
        config_service,
        db=db,
        tenant_id=7,
        include_supported_visibilities=True,
    )

    assert rules["max_file_size_mb"] == 0
    assert rules["supported_visibilities"] == []


@pytest.mark.behavioral
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("driver_name", "options", "expected_visibilities"),
    [
        ("local", {}, ["private", "public"]),
        ("qiniu-kodo", {"is_private": True}, ["private"]),
        ("qiniu-kodo", {"is_private": False}, ["public"]),
        ("qiniu-kodo", {"is_private": "false"}, []),
        ("qiniu-kodo", {"is_private": 0}, []),
        ("qiniu-kodo", {}, []),
        ("unregistered-fixture", {}, []),
        (None, {}, []),
    ],
)
async def test_resolve_attachment_upload_rules_projects_effective_visibilities(
    monkeypatch, driver_name, options, expected_visibilities
) -> None:
    tenant = SimpleNamespace(
        has_active_plan=True, get_quota_value=lambda _key, _default: 20
    )
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: tenant)
    config_service = AsyncMock()
    config_service.get_tenant_config.side_effect = [".png", ".exe"]
    config_service.get_platform_config.return_value = 64
    resolve_context = AsyncMock()
    monkeypatch.setattr(StorageConfigResolver, "resolve_context", resolve_context)
    if driver_name is None:
        resolve_context.side_effect = BusinessException()
    else:
        config = StorageConfig(
            driver=driver_name,
            root_path="fictional-bucket",
            base_url="https://cdn.example.invalid",
            options={"access_key": "fixture-ak", "secret_key": "fixture-sk", **options},
        )
        resolve_context.return_value = ("custom", config, True)
    if driver_name == "qiniu-kodo":
        driver_class = load_plugin_module("qiniu-kodo", "driver").KodoStorageDriver
        monkeypatch.setitem(storage_manager._drivers, driver_name, driver_class)

    rules = await resolve_attachment_upload_rules(
        config_service,
        db=db,
        tenant_id=7,
        include_supported_visibilities=True,
    )

    resolve_context.assert_awaited_once_with(7)
    assert rules == {
        "allowed_extensions": ".png",
        "denied_extensions": ".exe",
        "max_file_size_mb": 20,
        "supported_visibilities": expected_visibilities,
    }


def test_kb_helper_pure_builders() -> None:
    assert resolve_document_type("report.PDF") == "pdf"
    assert build_content_hash("hello") == build_content_hash(b"hello")
    assert build_qa_content("Q1", "A1") == "Q: Q1\nA: A1"
    payload = build_document_progress_payload(
        SimpleNamespace(status="pending", chunk_count=3),
        None,
    )
    assert payload == {
        "stage": "pending",
        "progress": 0,
        "total_chunks": 3,
        "processed_chunks": 0,
    }


@pytest.mark.asyncio
async def test_create_url_import_documents_skips_invalid_and_duplicate_urls() -> None:
    created_docs: list[dict[str, object]] = []

    class _DocService:
        async def get_by_kb_and_hash(self, kb_id: int, file_hash: str):
            _ = kb_id
            return file_hash == build_content_hash("https://duplicate.example")

        async def create(self, payload: dict[str, object]):
            created_docs.append(payload)
            return SimpleNamespace(to_dict=lambda: {"id": len(created_docs), **payload})

    docs = await create_url_import_documents(
        doc_service=_DocService(),
        kb_id=5,
        urls=[
            "   ",
            "ftp://invalid.example",
            "https://duplicate.example",
            "https://valid.example",
        ],
    )

    assert len(docs) == 1
    assert docs[0]["source_url"] == "https://valid.example"
