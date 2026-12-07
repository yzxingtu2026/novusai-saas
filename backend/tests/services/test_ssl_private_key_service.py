"""Exercise SSL key disclosure with generated PEM, signed sessions and real SQLite."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Response
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import security
from app.core.base_model import utc_now
from app.core.config import settings
from app.exceptions import BusinessException, NotFoundException, RateLimitException
from app.models import Admin, TenantAdmin
from app.models.auth.permission import Permission
from app.models.system.operation_log import OperationLog
from app.models.tenant.tenant_plan import TenantPlan
from app.schemas.tenant.ssl import SslPrivateKeyRequest
from app.services.system import ssl_private_key_service
from app.services.system.ssl_private_key_service import SslPrivateKeyService
from tests.route_test_helpers import make_authenticated_request
from tests.services import test_domain_lifecycle_audit as lifecycle
from tests.services.test_ssl_api_trigger_contract import add_cert, add_domain

pytestmark = [pytest.mark.asyncio, pytest.mark.behavioral]
domain_db = lifecycle.domain_db

PASSWORD = "generated-fixture-password"
TRACE_ID = "5631ca7a-12e6-4537-bb7a-a4ab494c4eff"
EXPORT_PERMISSION = "tenant_domain:ssl_export_private_key"
DETAIL_PERMISSION = "tenant_domain:ssl_detail"


@pytest.fixture(scope="module")
def password_hash():
    return security.get_password_hash(PASSWORD)


@pytest.fixture
def private_key_db(domain_db, monkeypatch):
    OperationLog.__table__.create(bind=domain_db.session.bind)
    encryption = Fernet.generate_key()
    monkeypatch.setattr(
        ssl_private_key_service.SslCertificateService,
        "_get_encryption_key",
        AsyncMock(return_value=encryption.decode()),
    )
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_STATUS_PATH", "")
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS", "")
    monkeypatch.setattr(security, "is_token_revoked", AsyncMock(return_value=False))
    increment = AsyncMock(return_value=1)
    monkeypatch.setattr(ssl_private_key_service, "cache_increment", increment)
    return domain_db, Fernet(encryption), increment


def _grant_tenant_permissions(db, *codes):
    plan = db.session.get(TenantPlan, 1)
    for code in codes:
        resource, _, action = code.partition(":")
        plan.permissions.append(
            Permission(
                code=code,
                name=code,
                type="operation",
                scope="tenant",
                resource=resource,
                action=action,
                is_enabled=True,
            )
        )
    db.session.commit()


def _actor(surface, password_hash):
    if surface == "admin":
        return Admin(
            id=21,
            username="fixture-super-admin",
            password_hash=password_hash,
            is_super=True,
        )
    return TenantAdmin(
        id=22,
        tenant_id=1,
        username="fixture-tenant-owner",
        password_hash=password_hash,
        is_owner=True,
    )


def _request(
    surface,
    actor,
    *permissions,
    scheme="https",
    claims=None,
    method="POST",
    tail="private-key",
):
    scope = security.TOKEN_SCOPE_ADMIN
    extra = {}
    path = f"/tenants/1/domains/1/ssl/{tail}".removesuffix("/")
    if surface == "tenant":
        scope = security.TOKEN_SCOPE_TENANT_ADMIN
        extra = {"tenant_id": actor.tenant_id}
        path = f"/domains/1/ssl/{tail}".removesuffix("/")
    token, _ = security.create_access_token(
        actor.id, scope, extra_claims={**extra, **(claims or {})}
    )
    request = make_authenticated_request(*permissions, method=method, path=path)
    request.scope["scheme"] = scheme
    request.scope["server"] = ("shop1.example.com", 443 if scheme == "https" else 80)
    request.scope["headers"] = [(b"authorization", b"Bearer " + token.encode())]
    request.state.trace_id = TRACE_ID
    return request


def _install_pem(db, encryption, domain, *, cert_id=41, names=(), status="active"):
    cert = add_cert(db, domain, cert_id=cert_id, status=status)
    certificate, key = lifecycle.certificate(
        names=[domain.domain] if names == () else names, cn=domain.domain
    )
    cert.certificate = certificate
    cert.private_key_encrypted = encryption.encrypt(key.encode()).decode()
    db.session.commit()
    return cert, key


async def _call_route(surface, actor, request, db, *, body=None, headers=None):
    if surface == "admin":
        from app.api.admin.tenant_domains import router

        path = "/tenants/{tenant_id}/domains/{domain_id}/ssl"
        tenant = {"tenant_id": 1}
    else:
        from app.api.tenant.domains import router

        path = "/domains/{domain_id}/ssl"
        tenant = {}
    if body is not None:
        path += "/private-key"
    endpoint = next(route.endpoint for route in router.routes if route.path == path)
    params = {"request": request, "db": db, "current_admin": actor, "domain_id": 1}
    if body is not None:
        params.update(data=body, response=headers)
    return await endpoint(**params, **tenant)


def _audits(db):
    with Session(db.session.bind) as reader:
        return list(reader.scalars(select(OperationLog)).all())


@pytest.mark.parametrize("surface", ["admin", "tenant"])
async def test_only_step_up_route_releases_exact_key_with_persisted_audit(
    private_key_db, password_hash, surface
):
    db, encryption, increment = private_key_db
    domain = add_domain(db)
    cert, private_key = _install_pem(db, encryption, domain)
    if surface == "tenant":
        _grant_tenant_permissions(db, EXPORT_PERMISSION, DETAIL_PERMISSION)
    actor = _actor(surface, password_hash)
    detail_request = _request(surface, actor, DETAIL_PERMISSION, method="GET", tail="")
    summary = await _call_route(surface, actor, detail_request, db)
    assert summary["data"]["can_export_private_key"] is True
    assert summary["data"]["dns_names"] == [domain.domain]
    assert "private_key" not in summary["data"]
    assert private_key not in str(summary)
    assert _audits(db) == []
    increment.assert_not_awaited()

    body = SslPrivateKeyRequest(certificate_id=cert.id, password=PASSWORD)
    with pytest.raises(HTTPException) as missing_permission:
        await _call_route(
            surface,
            actor,
            _request(surface, actor, DETAIL_PERMISSION),
            db,
            body=body,
            headers=Response(),
        )
    assert missing_permission.value.status_code == 403
    increment.assert_not_awaited()

    headers = Response()
    request = _request(surface, actor, EXPORT_PERMISSION, DETAIL_PERMISSION)
    result = await _call_route(surface, actor, request, db, body=body, headers=headers)
    assert result["data"] == {"private_key": private_key}
    assert (
        headers.headers["cache-control"]
        == "private, no-store, no-cache, must-revalidate"
    )
    increment.assert_awaited_once_with(
        f"auth:ssl-key-export:{surface}:{actor.id}", ttl=600
    )
    [audit] = _audits(db)
    assert (
        audit.user_type,
        audit.user_id,
        audit.tenant_id,
        audit.path,
        audit.module,
        audit.action,
        audit.resource,
        audit.trace_id,
    ) == (
        "admin" if surface == "admin" else "tenant_admin",
        actor.id,
        None if surface == "admin" else domain.tenant_id,
        request.url.path,
        "tenant_domain",
        "ssl_private_key_accessed",
        EXPORT_PERMISSION,
        TRACE_ID,
    )
    assert audit.request_body == {
        "tenant_id": domain.tenant_id,
        "domain_id": domain.id,
        "certificate_id": cert.id,
    }
    assert (audit.status_code, audit.response_code) == (200, 0)


@pytest.mark.parametrize(
    ("names", "clock_shift"),
    [
        ("wildcard", 0),
        ("extra-name", 0),
        ("wrong-host", 0),
        ("no-san", 0),
        ("exact", -35),
        ("exact", 3),
    ],
)
async def test_certificate_must_currently_cover_one_exact_dns_san(
    private_key_db, password_hash, monkeypatch, names, clock_shift
):
    db, encryption, _ = private_key_db
    domain = add_domain(db)
    actor = _actor("admin", password_hash)
    request = _request("admin", actor)
    alternatives = {
        "wildcard": ["*.example.com"],
        "extra-name": [domain.domain, "second.example.com"],
        "wrong-host": ["different.example.com"],
        "no-san": None,
        "exact": [domain.domain],
    }
    fixture_now = utc_now() + timedelta(days=clock_shift)
    monkeypatch.setattr(lifecycle, "utc_now", lambda: fixture_now)
    cert, _ = _install_pem(db, encryption, domain, names=alternatives[names])
    service = SslPrivateKeyService(db)
    assert await service.can_export(request, "admin", actor, domain, cert) is False
    with pytest.raises(NotFoundException) as denied:
        await service.reveal(request, "admin", actor, domain, cert.id, PASSWORD)
    assert denied.value.status_code == 404
    assert _audits(db) == []


@pytest.mark.parametrize(
    "case",
    [
        "owner-missing",
        "actor-tenant",
        "session-tenant",
        "revoked-session",
        "impersonated",
        "http",
        "export-grant-missing",
        "detail-grant-missing",
    ],
)
async def test_sensitive_access_rejects_untrusted_actor_before_password_or_audit(
    private_key_db, password_hash, monkeypatch, case
):
    db, encryption, increment = private_key_db
    domain = add_domain(db)
    cert, _ = _install_pem(db, encryption, domain)
    if case == "export-grant-missing":
        _grant_tenant_permissions(db, DETAIL_PERMISSION)
    elif case == "detail-grant-missing":
        _grant_tenant_permissions(db, EXPORT_PERMISSION)
    else:
        _grant_tenant_permissions(db, EXPORT_PERMISSION, DETAIL_PERMISSION)
    actor = _actor("tenant", password_hash)
    claims = {}
    if case == "owner-missing":
        actor.is_owner = False
    if case == "actor-tenant":
        actor.tenant_id = 2
    if case == "session-tenant":
        claims["tenant_id"] = 2
    if case == "revoked-session":
        monkeypatch.setattr(security, "is_token_revoked", AsyncMock(return_value=True))
    if case == "impersonated":
        claims["impersonated_by"] = 21
    request = _request(
        "tenant", actor, scheme="http" if case == "http" else "https", claims=claims
    )
    service = SslPrivateKeyService(db)
    assert await service.can_export(request, "tenant", actor, domain, cert) is False
    with pytest.raises(BusinessException) as denied:
        await service.reveal(request, "tenant", actor, domain, cert.id, PASSWORD)
    assert denied.value.status_code == 403
    increment.assert_not_awaited()
    assert _audits(db) == []


@pytest.mark.parametrize("case", ["platform-role", "edge-owned"])
async def test_platform_detail_does_not_authorize_other_key_material(
    private_key_db, password_hash, monkeypatch, case
):
    db, encryption, increment = private_key_db
    domain = add_domain(db)
    cert, _ = _install_pem(db, encryption, domain)
    actor = _actor("admin", password_hash)
    if case == "edge-owned":
        monkeypatch.setattr(
            settings, "DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS", domain.domain
        )
    else:
        actor.is_super = False
    request = _request("admin", actor, EXPORT_PERMISSION, DETAIL_PERMISSION)
    service = SslPrivateKeyService(db)
    assert await service.can_export(request, "admin", actor, domain, cert) is False
    with pytest.raises(BusinessException) as denied:
        await service.reveal(request, "admin", actor, domain, cert.id, PASSWORD)
    assert denied.value.status_code == 403
    increment.assert_not_awaited()
    assert _audits(db) == []


async def test_stale_certificate_id_cannot_read_original_or_replacement_key(
    private_key_db, password_hash
):
    db, encryption, _ = private_key_db
    domain = add_domain(db)
    old, _ = _install_pem(db, encryption, domain, status="revoked")
    current, current_key = _install_pem(db, encryption, domain, cert_id=42)
    actor = _actor("admin", password_hash)
    request = _request("admin", actor)
    service = SslPrivateKeyService(db)
    with pytest.raises(NotFoundException) as denied:
        await service.reveal(request, "admin", actor, domain, old.id, PASSWORD)
    assert denied.value.status_code == 404
    assert _audits(db) == []
    assert (
        await service.reveal(request, "admin", actor, domain, current.id, PASSWORD)
        == current_key
    )
    [audit] = _audits(db)
    assert audit.request_body["certificate_id"] == current.id


@pytest.mark.parametrize("wrong_key", ["ciphertext", "valid-unrelated-key"])
async def test_stored_key_must_decrypt_and_match_certificate(
    private_key_db, password_hash, wrong_key
):
    db, encryption, _ = private_key_db
    domain = add_domain(db)
    cert, _ = _install_pem(db, encryption, domain)
    if wrong_key == "ciphertext":
        cert.private_key_encrypted = "invalid-fixture-ciphertext"
    else:
        _, different_key = lifecycle.certificate(names=[domain.domain])
        cert.private_key_encrypted = encryption.encrypt(different_key.encode()).decode()
    db.session.commit()
    actor = _actor("admin", password_hash)
    request = _request("admin", actor)
    with pytest.raises(NotFoundException) as denied:
        await SslPrivateKeyService(db).reveal(
            request, "admin", actor, domain, cert.id, PASSWORD
        )
    assert denied.value.status_code == 404
    assert _audits(db) == []


@pytest.mark.parametrize(
    ("failure", "exception", "status"),
    [
        ("bad-password", BusinessException, 403),
        ("over-limit", RateLimitException, 429),
        ("redis-down", BusinessException, 503),
    ],
)
async def test_password_and_redis_limit_fail_closed_without_audit(
    private_key_db, password_hash, failure, exception, status
):
    db, encryption, increment = private_key_db
    domain = add_domain(db)
    cert, _ = _install_pem(db, encryption, domain)
    actor = _actor("admin", password_hash)
    if failure == "over-limit":
        increment.return_value = 6
    if failure == "redis-down":
        increment.side_effect = RedisError("test redis unavailable")
    request = _request("admin", actor)
    with pytest.raises(exception) as denied:
        await SslPrivateKeyService(db).reveal(
            request,
            "admin",
            actor,
            domain,
            cert.id,
            "different-test-password" if failure == "bad-password" else PASSWORD,
        )
    assert denied.value.status_code == status
    increment.assert_awaited_once_with(f"auth:ssl-key-export:admin:{actor.id}", ttl=600)
    assert _audits(db) == []


@pytest.mark.parametrize("commit_success", [True, False])
async def test_key_is_held_until_audit_commit(
    private_key_db, password_hash, monkeypatch, commit_success
):
    db, encryption, _ = private_key_db
    domain = add_domain(db)
    cert, key = _install_pem(db, encryption, domain)
    actor = _actor("admin", password_hash)
    request = _request("admin", actor)
    entered_commit = asyncio.Event()
    release_commit = asyncio.Event()
    original_commit = db.commit

    async def gated_commit():
        pending = db.session.scalars(select(OperationLog)).one()
        assert pending.request_body["certificate_id"] == cert.id
        entered_commit.set()
        await release_commit.wait()
        if not commit_success:
            await db.rollback()
            raise RuntimeError("test audit commit rejected")
        await original_commit()

    monkeypatch.setattr(db, "commit", gated_commit)
    reveal = asyncio.create_task(
        SslPrivateKeyService(db).reveal(
            request, "admin", actor, domain, cert.id, PASSWORD
        )
    )
    at_commit = asyncio.create_task(entered_commit.wait())
    try:
        finished, _ = await asyncio.wait(
            (at_commit, reveal), timeout=5, return_when=asyncio.FIRST_COMPLETED
        )
        if reveal in finished:
            await reveal
        assert at_commit in finished
        assert not reveal.done()
        release_commit.set()
        if commit_success:
            assert await reveal == key
            [audit] = _audits(db)
            assert audit.request_body["certificate_id"] == cert.id
        else:
            with pytest.raises(
                RuntimeError, match="test audit commit rejected"
            ) as error:
                await reveal
            assert "PRIVATE KEY" not in str(error.value)
            assert _audits(db) == []
    finally:
        at_commit.cancel()
        if not reveal.done():
            reveal.cancel()
        await asyncio.gather(at_commit, reveal, return_exceptions=True)
