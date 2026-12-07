"""Read public, atomic deployment HTTPS evidence without probing tenant hosts."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import settings
from app.core.domains import normalize_hostname, normalize_tenant_suffix


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except ValueError:
        return None


def _entry(domain: str) -> tuple[dict | None, datetime | None]:
    try:
        path = Path(settings.DOMAIN_EDGE_HTTPS_STATUS_PATH)
        if path.stat().st_size > 1024 * 1024:
            return None, None
        document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("version") != 1 or not isinstance(
            document.get("domains"), dict
        ):
            return None, None
        hostname = normalize_hostname(domain)
        domains = document["domains"]
        entry = domains.get(hostname)
        if entry is None:
            suffix = normalize_tenant_suffix(settings.TENANT_DOMAIN_SUFFIX)
            if hostname.endswith(suffix) and hostname.count(".") == suffix.count("."):
                entry = domains.get("*" + suffix)
        return entry if isinstance(entry, dict) else None, _timestamp(
            document.get("checked_at")
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return None, None


def is_edge_managed_exact(domain: str) -> bool:
    """An exact entry is reserved by deployment even when evidence is stale."""
    if not settings.DOMAIN_EDGE_HTTPS_STATUS_PATH:
        return False
    try:
        path = Path(settings.DOMAIN_EDGE_HTTPS_STATUS_PATH)
        if path.stat().st_size > 1024 * 1024:
            return False
        document = json.loads(path.read_text(encoding="utf-8"))
        return document.get("version") == 1 and normalize_hostname(
            domain
        ) in document.get("domains", {})
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def get_edge_https(domain: str) -> dict | None:
    if not settings.DOMAIN_EDGE_HTTPS_STATUS_PATH:
        return None
    entry, checked_at = _entry(domain)
    now = datetime.now(timezone.utc)
    result = {
        "status": "unknown",
        "issuer": None,
        "issued_at": None,
        "expires_at": None,
        "fingerprint_sha256": None,
        "checked_at": checked_at,
        "renewal": "unknown",
    }
    if (
        not entry
        or not checked_at
        or not (timedelta(0) <= now - checked_at <= timedelta(minutes=20))
    ):
        return result
    certificate = entry.get("certificate")
    if not isinstance(certificate, dict):
        return result
    issued_at = _timestamp(certificate.get("issued_at"))
    expires_at = _timestamp(certificate.get("expires_at"))
    fingerprint = certificate.get("fingerprint_sha256")
    issuer = certificate.get("issuer")
    if not (
        issued_at
        and expires_at
        and issued_at < expires_at
        and isinstance(issuer, str)
        and issuer.strip()
        and isinstance(fingerprint, str)
        and len(fingerprint) == 64
        and all(ch in "0123456789abcdefABCDEF" for ch in fingerprint)
    ):
        return result
    result.update(
        issuer=issuer,
        issued_at=issued_at,
        expires_at=expires_at,
        fingerprint_sha256=fingerprint.lower(),
    )
    result["renewal"] = (
        "scheduled" if entry.get("renewal") == "scheduled" else "unknown"
    )
    if now >= expires_at:
        result["status"] = "expired"
    elif expires_at - now <= timedelta(days=30):
        result["status"] = "expiring"
    elif now >= issued_at:
        result["status"] = "active"
    return result
