"""Public deployment evidence is exact, scoped, and freshness bound."""

import json
from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.core.edge_https import get_edge_https, is_edge_managed_exact
from app.schemas.tenant.domain import TenantDomainResponse


def test_exact_precedes_default_wildcard_and_custom_is_not_wildcard(
    tmp_path, monkeypatch
):
    path = tmp_path / "edge.json"
    monkeypatch.setattr(settings, "DOMAIN_EDGE_HTTPS_STATUS_PATH", str(path))
    monkeypatch.setattr(settings, "TENANT_DOMAIN_SUFFIX", ".tenant.example.com")
    now = datetime.now(timezone.utc)

    def entry(issuer):
        return {
            "certificate": {
                "issuer": issuer,
                "issued_at": (now - timedelta(days=1)).isoformat(),
                "expires_at": (now + timedelta(days=90)).isoformat(),
                "fingerprint_sha256": "a" * 64,
            },
            "renewal": "scheduled",
        }

    path.write_text(
        json.dumps(
            {
                "version": 1,
                "checked_at": now.isoformat(),
                "domains": {
                    "*.tenant.example.com": entry("wildcard"),
                    "one.tenant.example.com": entry("exact"),
                },
            }
        )
    )
    assert get_edge_https("ONE.tenant.example.com.")["issuer"] == "exact"
    assert get_edge_https("two.tenant.example.com")["issuer"] == "wildcard"
    assert get_edge_https("nested.two.tenant.example.com")["status"] == "unknown"
    assert get_edge_https("custom.example.com")["status"] == "unknown"
    assert is_edge_managed_exact("one.tenant.example.com")
    assert not is_edge_managed_exact("two.tenant.example.com")

    for domain, kind in [
        ("two.tenant.example.com", "default"),
        ("one.tenant.example.com", "custom"),
    ]:
        response = TenantDomainResponse(
            id=1,
            tenant_id=1,
            domain=domain,
            domain_type=kind,
            is_verified=True,
            is_primary=False,
            ssl_status="none",
            cname_target=domain,
            created_at=now,
            updated_at=now,
        )
        assert response.cname_target is None
        assert response.edge_https.status == "active"

    path.write_text(
        json.dumps(
            {
                "version": 1,
                "checked_at": (now - timedelta(minutes=21)).isoformat(),
                "domains": {"one.tenant.example.com": entry("old")},
            }
        )
    )
    stale = get_edge_https("one.tenant.example.com")
    assert stale["status"] == "unknown"
    assert stale["issuer"] is None
    assert is_edge_managed_exact("one.tenant.example.com")
