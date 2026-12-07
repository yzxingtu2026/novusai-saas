"""Behavioral tests for the deployment-owned HTTPS status and public PEM."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes

from app.core.config import settings
from app.core.domain_edge_https import (
    get_edge_https,
    get_edge_https_public_certificate,
    is_edge_https_managed,
)
from app.schemas.tenant.domain import TenantDomainResponse
from tests.services.test_domain_lifecycle_audit import certificate

pytestmark = pytest.mark.behavioral


def certificate_metadata(names):
    pem, key = certificate(names=names)
    parsed = x509.load_pem_x509_certificate(pem.encode())
    return {
        "issuer": "Fixture CA",
        "issued_at": parsed.not_valid_before_utc.isoformat(),
        "expires_at": parsed.not_valid_after_utc.isoformat(),
        "fingerprint_sha256": parsed.fingerprint(hashes.SHA256()).hex(),
        "fullchain_pem": pem,
    }, key


def write_snapshot(path, entries, *, checked_at=None):
    checked_at = checked_at or datetime.now(timezone.utc)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "checked_at": checked_at.isoformat(),
                "domains": entries,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    path = tmp_path / "edge.json"
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_STATUS_PATH", str(path))
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS", "")
    return path


def test_exact_evidence_precedes_default_wildcard_and_expiration_is_current(snapshot):
    exact, _ = certificate_metadata(["acme.example.com"])
    wildcard, _ = certificate_metadata(["*.example.com"])
    write_snapshot(
        snapshot,
        {
            "acme.example.com": {"certificate": exact, "renewal": "unknown"},
            "*.example.com": {"certificate": wildcard, "renewal": "scheduled"},
        },
    )

    status, pem = get_edge_https_public_certificate(
        "ACME.example.com.", default_domain=True
    )
    assert status["fingerprint_sha256"] == exact["fingerprint_sha256"]
    assert status["status"] == "expiring"
    assert status["renewal"] == "unknown"
    assert status["has_public_certificate"] is True
    assert status["dns_names"] == ["acme.example.com"]
    assert pem == exact["fullchain_pem"]
    wildcard_status = get_edge_https("label.example.com", default_domain=True)
    assert wildcard_status["fingerprint_sha256"] == wildcard["fingerprint_sha256"]
    assert wildcard_status["renewal"] == "scheduled"
    assert wildcard_status["dns_names"] == ["*.example.com"]
    assert get_edge_https("nested.label.example.com", default_domain=True) is None
    assert get_edge_https("example.com", default_domain=True) is None
    assert get_edge_https("label.example.com") is None


def test_stale_or_missing_evidence_never_releases_host_ownership(snapshot, monkeypatch):
    metadata, _ = certificate_metadata(["short.example.com"])
    write_snapshot(
        snapshot,
        {"short.example.com": {"certificate": metadata, "renewal": "scheduled"}},
        checked_at=datetime.now(timezone.utc) - timedelta(minutes=21),
    )
    stale, pem = get_edge_https_public_certificate("short.example.com")
    assert (stale["status"], stale["renewal"], stale["fingerprint_sha256"], pem) == (
        "unknown",
        "unknown",
        None,
        None,
    )
    assert is_edge_https_managed("short.example.com")

    monkeypatch.setattr(
        settings, "DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS", "SHORT.example.com."
    )
    snapshot.write_text("{bad evidence", encoding="utf-8")
    assert get_edge_https("short.example.com") == {
        "status": "unknown",
        "issuer": None,
        "issued_at": None,
        "expires_at": None,
        "fingerprint_sha256": None,
        "checked_at": None,
        "renewal": "unknown",
        "has_public_certificate": False,
        "dns_names": [],
    }
    snapshot.unlink()
    assert is_edge_https_managed("short.example.com")
    assert not is_edge_https_managed("other.example.com")


@pytest.mark.parametrize("broken_part", ["private", "fingerprint", "different-host"])
def test_unacceptable_public_pem_is_omitted_without_discarding_metadata(
    snapshot, broken_part
):
    names = [
        "other.example.com" if broken_part == "different-host" else "short.example.com"
    ]
    metadata, key = certificate_metadata(names)
    if broken_part == "private":
        metadata["fullchain_pem"] += key
    if broken_part == "fingerprint":
        metadata["fingerprint_sha256"] = "0" * 64
    write_snapshot(
        snapshot,
        {"short.example.com": {"certificate": metadata, "renewal": "scheduled"}},
    )
    status, pem = get_edge_https_public_certificate("short.example.com")
    assert status["fingerprint_sha256"] == metadata["fingerprint_sha256"]
    assert status["has_public_certificate"] is False
    assert status["dns_names"] == []
    assert pem is None


def test_missing_or_nonregular_snapshot_is_ignored(snapshot):
    snapshot.mkdir()
    assert get_edge_https("short.example.com") is None
    snapshot.rmdir()
    snapshot.write_bytes(b" " * (256 * 1024 + 1))
    assert get_edge_https("short.example.com") is None


def test_domain_projection_keeps_pem_private_and_hides_cname_only_for_managed_domains(
    snapshot,
):
    metadata, _ = certificate_metadata(["short.example.com"])
    write_snapshot(
        snapshot,
        {"short.example.com": {"certificate": metadata, "renewal": "scheduled"}},
    )
    now = datetime.now(timezone.utc)
    shared = {
        "id": 1,
        "tenant_id": 1,
        "is_primary": False,
        "ssl_status": "none",
        "created_at": now,
        "updated_at": now,
    }
    expected_target = "acme.example.com"
    verified = TenantDomainResponse(
        **shared,
        domain="short.example.com",
        is_verified=True,
        cname_target=expected_target,
    )
    unverified = TenantDomainResponse(
        **shared, domain="short.example.com", is_verified=False
    )
    default = TenantDomainResponse(
        **shared, domain="acme.example.com", domain_type="default", is_verified=True
    )
    ordinary = TenantDomainResponse(
        **shared, domain="other.example.com", is_verified=False
    )
    for entry in (verified, unverified, default, ordinary):
        entry.set_cname_target(expected_target)

    assert [
        entry.cname_target for entry in (verified, unverified, default, ordinary)
    ] == [None, None, None, expected_target]
    assert (unverified.edge_https_managed, unverified.edge_https) == (True, None)
    assert not ordinary.edge_https_managed
    serialized = verified.model_dump_json()
    assert "BEGIN CERTIFICATE" not in serialized
    assert verified.edge_https["has_public_certificate"] is True
    ordinary.set_cname_target(ordinary.domain)
    assert ordinary.cname_target is None
