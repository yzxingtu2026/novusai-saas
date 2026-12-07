"""Behavioral ingress key tests using disposable SQLite and generated keypairs."""

import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response
from sqlalchemy import select

from app.core import deps, edge_private_keys
from app.core.base_model import utc_now
from app.core.config import settings
from app.exceptions import BusinessException, NotFoundException
from app.models.system.operation_log import OperationLog
from app.schemas.tenant.ssl import SslManagedPrivateKeyRequest, SslPrivateKeyRequest
from app.services.system import ssl_private_key_service
from tests.services import test_ssl_private_key_service as existing
from tests.services.test_edge_https_status import certificate_metadata, write_snapshot
from tests.services.test_ssl_api_trigger_contract import add_domain

pytestmark = pytest.mark.behavioral
domain_db = existing.domain_db
private_key_db = existing.private_key_db
password_hash = existing.password_hash

LINUX_ROOT = sys.platform.startswith("linux") and os.geteuid() == 0
DETAIL = existing.DETAIL_PERMISSION
EXPORT = existing.EXPORT_PERMISSION
ADMIN_URL = "/tenants/1/domains/1/ssl"
TENANT_URL = "/domains/1/ssl"


@pytest.fixture
def projection(tmp_path, monkeypatch, private_key_db):
    snapshot = tmp_path / "public.json"
    directory = tmp_path / "private-keys"
    directory.mkdir(mode=0o750)
    directory.chmod(0o750)
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_STATUS_PATH", str(snapshot))
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_PRIVATE_KEY_DIR", str(directory))
    monkeypatch.setattr(
        settings, "SECRET_KEY", "test-only-ssl-managed-fingerprint-signing-key"
    )

    def put_key(fingerprint, key):
        path = directory / f"{fingerprint}.pem"
        path.write_bytes(key.encode("ascii"))
        path.chmod(0o640)
        return path

    def publish(domain, metadata, key=None, *, checked_at=None):
        write_snapshot(
            snapshot,
            {domain: {"certificate": metadata, "renewal": "scheduled"}},
            checked_at=checked_at,
        )
        if key is not None:
            put_key(metadata["fingerprint_sha256"], key)

    if LINUX_ROOT:
        has_key = edge_private_keys.has_projected_key
        match_key = edge_private_keys.get_matching_projected_key
    else:
        # Exercising root ownership and POSIX file modes requires a Linux
        # filesystem. On other hosts only this storage boundary is adapted.
        def has_key(fingerprint):
            return (directory / f"{fingerprint}.pem").is_file()

        def match_key(fingerprint, pem):
            if not has_key(fingerprint):
                return None
            key = (directory / f"{fingerprint}.pem").read_text(encoding="ascii")
            try:
                ssl_private_key_service.SslCertificateService._validate_certificate(
                    pem, key
                )
            except BusinessException:
                return None
            return key

    has = Mock(wraps=has_key)
    match = Mock(wraps=match_key)
    monkeypatch.setattr(ssl_private_key_service, "has_projected_key", has)
    monkeypatch.setattr(ssl_private_key_service, "get_matching_projected_key", match)
    return SimpleNamespace(
        directory=directory, publish=publish, put_key=put_key, has=has, match=match
    )


def _managed_domain(db, *, wildcard=False):
    domain = add_domain(db, managed=wildcard)
    if not wildcard:
        domain.domain = "shop.example.com"
        db.session.commit()
    return domain


async def _call_route(surface, actor, request, db, *, tail, body=None, headers=None):
    if surface == "admin":
        from app.api.admin.tenant_domains import router

        base = "/tenants/{tenant_id}/domains/{domain_id}/ssl"
        tenant = {"tenant_id": 1}
    else:
        from app.api.tenant.domains import router

        base = "/domains/{domain_id}/ssl"
        tenant = {}
    endpoint = next(
        route.endpoint
        for route in router.routes
        if route.path == f"{base}/{tail}" and request.method in route.methods
    )
    args = {"request": request, "db": db, "current_admin": actor, "domain_id": 1}
    if body is not None:
        args.update(data=body, response=headers)
    return await endpoint(**args, **tenant)


async def _public(surface, actor, db, **options):
    request = existing._request(
        surface, actor, DETAIL, method="GET", tail="public-certificate", **options
    )
    return await _call_route(surface, actor, request, db, tail="public-certificate")


async def _reveal(actor, db, fingerprint, *, password=existing.PASSWORD, **options):
    request = existing._request("admin", actor, EXPORT, **options)
    body = SslManagedPrivateKeyRequest(
        fingerprint_sha256=fingerprint, password=password
    )
    headers = Response()
    result = await _call_route(
        "admin", actor, request, db, tail="private-key", body=body, headers=headers
    )
    return result, headers


@pytest.mark.parametrize("wildcard", [False, True])
async def test_super_admin_copies_current_managed_leaf_and_key_with_separate_reads(
    private_key_db, password_hash, projection, wildcard
):
    db, _encryption, increment = private_key_db
    domain = _managed_domain(db, wildcard=wildcard)
    name = "*.e2.dakkii.cn" if wildcard else domain.domain
    metadata, private_key = certificate_metadata([name])
    projection.publish(name, metadata, private_key)
    fingerprint = metadata["fingerprint_sha256"]
    platform = existing._actor("admin", password_hash)
    owner = existing._actor("tenant", password_hash)
    existing._grant_tenant_permissions(db, EXPORT, DETAIL)

    platform_public = await _public("admin", platform, db)
    owner_public = await _public("tenant", owner, db)
    assert platform_public["data"] == {
        "certificate": metadata["fullchain_pem"],
        "managed_private_key_fingerprint": fingerprint,
    }
    assert owner_public["data"] == {"certificate": metadata["fullchain_pem"]}
    projection.has.assert_called_once_with(fingerprint)
    projection.match.assert_not_called()
    assert existing._audits(db) == []
    increment.assert_not_awaited()

    response, headers = await _reveal(platform, db, fingerprint)
    assert response["data"] == {"private_key": private_key}
    assert (
        headers.headers["cache-control"]
        == "private, no-store, no-cache, must-revalidate"
    )
    projection.match.assert_called_once_with(fingerprint, metadata["fullchain_pem"])
    increment.assert_awaited_once_with(
        f"auth:ssl-key-export:admin:{platform.id}", ttl=600
    )
    [audit] = existing._audits(db)
    assert (audit.user_type, audit.user_id, audit.tenant_id, audit.trace_id) == (
        "admin",
        platform.id,
        None,
        existing.TRACE_ID,
    )
    assert (audit.action, audit.resource, audit.method, audit.path) == (
        "ssl_private_key_accessed",
        EXPORT,
        "POST",
        f"{ADMIN_URL}/private-key",
    )
    assert audit.request_body == {
        "tenant_id": domain.tenant_id,
        "domain_id": domain.id,
        "fingerprint_sha256": fingerprint,
    }
    assert (audit.status_code, audit.response_code) == (200, 0)


@pytest.mark.parametrize("reason", ["ordinary_admin", "impersonated", "http"])
async def test_managed_key_never_advertises_to_untrusted_sessions_or_loads_the_key(
    private_key_db, password_hash, projection, reason
):
    db, _encryption, increment = private_key_db
    domain = _managed_domain(db)
    metadata, key = certificate_metadata([domain.domain])
    projection.publish(domain.domain, metadata, key)
    actor = existing._actor("admin", password_hash)
    options = {}
    if reason == "ordinary_admin":
        actor.is_super = False
    elif reason == "impersonated":
        options["claims"] = {"impersonated_by": 42}
    else:
        options["scheme"] = "http"

    result = await _public("admin", actor, db, **options)
    assert result["data"] == {"certificate": metadata["fullchain_pem"]}
    with pytest.raises(BusinessException) as denied:
        await _reveal(actor, db, metadata["fingerprint_sha256"], **options)
    assert denied.value.status_code == 403
    projection.has.assert_not_called()
    projection.match.assert_not_called()
    increment.assert_not_awaited()
    assert existing._audits(db) == []


async def test_managed_key_post_requires_dedicated_permission_and_current_password(
    private_key_db, password_hash, projection
):
    db, _encryption, increment = private_key_db
    domain = _managed_domain(db)
    metadata, key = certificate_metadata([domain.domain])
    projection.publish(domain.domain, metadata, key)
    actor = existing._actor("admin", password_hash)
    fingerprint = metadata["fingerprint_sha256"]
    request = existing._request("admin", actor, DETAIL)
    body = SslManagedPrivateKeyRequest(
        fingerprint_sha256=fingerprint, password=existing.PASSWORD
    )
    with pytest.raises(HTTPException) as forbidden:
        await _call_route(
            "admin",
            actor,
            request,
            db,
            tail="private-key",
            body=body,
            headers=Response(),
        )
    assert forbidden.value.status_code == 403
    increment.assert_not_awaited()

    with pytest.raises(BusinessException) as mismatch:
        await _reveal(actor, db, fingerprint, password="incorrect-fixture-password")
    assert mismatch.value.status_code == 403
    increment.assert_awaited_once_with(f"auth:ssl-key-export:admin:{actor.id}", ttl=600)
    projection.match.assert_not_called()
    assert existing._audits(db) == []


async def test_managed_request_schema_is_exclusive_and_platform_only(
    private_key_db, password_hash, projection
):
    from app.api.admin.tenant_domains import router as admin_router
    from app.api.tenant.domains import router as tenant_router

    db, _encryption, increment = private_key_db
    domain = _managed_domain(db)
    metadata, key = certificate_metadata([domain.domain])
    projection.publish(domain.domain, metadata, key)
    existing._grant_tenant_permissions(db, EXPORT, DETAIL)
    platform = existing._actor("admin", password_hash)
    owner = existing._actor("tenant", password_hash)
    app = FastAPI()
    app.include_router(admin_router, prefix="/admin")
    app.include_router(tenant_router, prefix="/tenant")

    async def fixture_database():
        return db

    async def platform_actor():
        return platform

    async def tenant_actor():
        return owner

    app.dependency_overrides[deps.get_db] = fixture_database
    app.dependency_overrides[deps.get_current_active_admin] = platform_actor
    app.dependency_overrides[deps.get_current_active_tenant_admin] = tenant_actor

    @app.middleware("http")
    async def fixture_permissions(request, call_next):
        request.state.user_permissions = {DETAIL, EXPORT}
        return await call_next(request)

    body = {
        "fingerprint_sha256": metadata["fingerprint_sha256"],
        "password": existing.PASSWORD,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://fixture.local"
    ) as client:
        tenant_use = await client.post(f"/tenant{TENANT_URL}/private-key", json=body)
        both_ids = await client.post(
            f"/admin{ADMIN_URL}/private-key", json={**body, "certificate_id": 41}
        )
    assert tenant_use.status_code == both_ids.status_code == 422
    assert all("private_key" not in reply.json() for reply in (tenant_use, both_ids))
    assert {tuple(issue["loc"]) for issue in tenant_use.json()["detail"]} == {
        ("body", "certificate_id"),
        ("body", "fingerprint_sha256"),
    }
    assert {
        (tuple(issue["loc"]), issue["type"]) for issue in both_ids.json()["detail"]
    } == {
        (("body", "SslPrivateKeyRequest", "fingerprint_sha256"), "extra_forbidden"),
        (("body", "SslManagedPrivateKeyRequest", "certificate_id"), "extra_forbidden"),
    }
    projection.match.assert_not_called()
    increment.assert_not_awaited()
    assert existing._audits(db) == []

    # The older tenant request type also cannot fall back to a projected key.
    request = existing._request("tenant", owner, EXPORT, DETAIL)
    legacy_body = SslPrivateKeyRequest(certificate_id=41, password=existing.PASSWORD)
    with pytest.raises(BusinessException) as denial:
        await _call_route(
            "tenant",
            owner,
            request,
            db,
            tail="private-key",
            body=legacy_body,
            headers=Response(),
        )
    assert denial.value.status_code == 403
    projection.match.assert_not_called()


@pytest.mark.parametrize(
    "state", ["stale_snapshot", "expired_leaf", "rotated_leaf", "mismatched_key"]
)
async def test_managed_key_fails_closed_when_public_evidence_or_key_changes(
    private_key_db, password_hash, projection, state, monkeypatch
):
    db, _encryption, _increment = private_key_db
    domain = _managed_domain(db)
    with monkeypatch.context() as clock:
        if state == "expired_leaf":
            clock.setattr(
                existing.lifecycle, "utc_now", lambda: utc_now() - timedelta(days=45)
            )
        metadata, key = certificate_metadata([domain.domain])
    fingerprint = metadata["fingerprint_sha256"]
    projection.publish(domain.domain, metadata, key)
    actor = existing._actor("admin", password_hash)

    if state == "stale_snapshot":
        stale = datetime.now(timezone.utc) - timedelta(minutes=21)
        projection.publish(domain.domain, metadata, checked_at=stale)
    elif state == "rotated_leaf":
        replacement, replacement_key = certificate_metadata([domain.domain])
        projection.publish(domain.domain, replacement, replacement_key)
        public = await _public("admin", actor, db)
        assert public["data"] == {
            "certificate": replacement["fullchain_pem"],
            "managed_private_key_fingerprint": replacement["fingerprint_sha256"],
        }
    elif state == "mismatched_key":
        _unrelated, unrelated_key = certificate_metadata(["other.example.com"])
        projection.put_key(fingerprint, unrelated_key)
    elif state == "expired_leaf":
        public = await _public("admin", actor, db)
        assert public["data"] == {"certificate": metadata["fullchain_pem"]}

    with pytest.raises(NotFoundException) as denied:
        await _reveal(actor, db, fingerprint)
    assert denied.value.status_code == 404
    if state == "mismatched_key":
        projection.match.assert_called_once_with(fingerprint, metadata["fullchain_pem"])
    else:
        projection.match.assert_not_called()
    assert existing._audits(db) == []


async def test_managed_key_waits_for_successful_audit_commit(
    private_key_db, password_hash, projection, monkeypatch
):
    db, _encryption, _increment = private_key_db
    domain = _managed_domain(db)
    metadata, key = certificate_metadata([domain.domain])
    projection.publish(domain.domain, metadata, key)
    actor = existing._actor("admin", password_hash)
    fingerprint = metadata["fingerprint_sha256"]
    entering_commit = asyncio.Event()
    finish_commit = asyncio.Event()

    async def failed_commit():
        record = db.session.scalars(select(OperationLog)).one()
        assert record.request_body == {
            "tenant_id": domain.tenant_id,
            "domain_id": domain.id,
            "fingerprint_sha256": fingerprint,
        }
        entering_commit.set()
        await finish_commit.wait()
        await db.rollback()
        raise RuntimeError("fixture audit commit failed")

    monkeypatch.setattr(db, "commit", failed_commit)
    disclosure = asyncio.create_task(_reveal(actor, db, fingerprint))
    boundary = asyncio.create_task(entering_commit.wait())
    try:
        finished, _ = await asyncio.wait(
            (disclosure, boundary), timeout=5, return_when=asyncio.FIRST_COMPLETED
        )
        if disclosure in finished:
            await disclosure
        assert boundary in finished and not disclosure.done()
        finish_commit.set()
        with pytest.raises(RuntimeError, match="fixture audit commit failed"):
            await disclosure
        assert existing._audits(db) == []
    finally:
        for task in (disclosure, boundary):
            if not task.done():
                task.cancel()
        await asyncio.gather(disclosure, boundary, return_exceptions=True)


@pytest.mark.skipif(not LINUX_ROOT, reason="Linux root-owned projection fixture")
@pytest.mark.parametrize(
    "unsafe_projection",
    [
        "directory_mode",
        "file_mode",
        "foreign_group",
        "symbolic_link",
        "hard_link",
        "wrong_key",
    ],
)
def test_linux_projection_reads_matching_generated_key_and_refuses_unsafe_files(
    projection, tmp_path, unsafe_projection
):
    metadata, key = certificate_metadata(["shop.example.com"])
    fingerprint = metadata["fingerprint_sha256"]
    pem = metadata["fullchain_pem"]
    path = projection.put_key(fingerprint, key)
    assert edge_private_keys.has_projected_key(fingerprint)
    assert edge_private_keys.get_matching_projected_key(fingerprint, pem) == key

    if unsafe_projection == "directory_mode":
        projection.directory.chmod(0o755)
    elif unsafe_projection == "file_mode":
        path.chmod(0o644)
    elif unsafe_projection == "foreign_group":
        os.chown(path, 0, path.stat().st_gid + 1)
    elif unsafe_projection == "symbolic_link":
        actual = path.rename(tmp_path / "other-key.pem")
        path.symlink_to(actual)
    elif unsafe_projection == "hard_link":
        os.link(path, tmp_path / "other-key.pem")
    else:
        _other, other_key = certificate_metadata(["other.example.com"])
        projection.put_key(fingerprint, other_key)

    assert edge_private_keys.has_projected_key(fingerprint) is (
        unsafe_projection == "wrong_key"
    )
    assert edge_private_keys.get_matching_projected_key(fingerprint, pem) is None
