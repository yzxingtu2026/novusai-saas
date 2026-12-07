"""Read bounded public TLS status published by the trusted deployment host."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from typing_extensions import TypedDict

from app.core.config import settings
from app.core.domains import normalize_hostname
from app.core.public_certificates import (
    certificate_covers_hostname,
    certificate_dns_names,
    format_public_chain,
    parse_public_chain,
)

_MAX_BYTES = 256 * 1024
_MAX_DOMAINS = 512
_MAX_AGE = timedelta(minutes=20)
_EXPIRING = timedelta(days=30)
_UTC_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)"
)
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_CERTIFICATE_FIELDS = {"issuer", "issued_at", "expires_at", "fingerprint_sha256"}
_CERTIFICATE_FIELDS_WITH_CHAIN = _CERTIFICATE_FIELDS | {"fullchain_pem"}


class EdgeHttpsStatus(TypedDict):
    status: Literal["active", "expiring", "expired", "unknown"]
    issuer: str | None
    issued_at: datetime | None
    expires_at: datetime | None
    fingerprint_sha256: str | None
    checked_at: datetime | None
    renewal: Literal["scheduled", "unknown"]
    has_public_certificate: bool
    dns_names: list[str]


@dataclass(frozen=True)
class _Certificate:
    issuer: str
    issued_at: datetime
    expires_at: datetime
    fingerprint_sha256: str
    chain: tuple[x509.Certificate, ...]


_Entry = tuple[_Certificate | None, bool]
_Snapshot = tuple[datetime | None, dict[str, _Entry]]


def _read_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not _UTC_TIMESTAMP.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _public_hostname(value: str) -> str | None:
    try:
        host = normalize_hostname(value)
    except ValueError:
        return None
    if "." not in host:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    return None


def _certificate(value: object, checked: datetime | None) -> _Certificate | None:
    if not isinstance(value, dict) or value.keys() not in (
        _CERTIFICATE_FIELDS,
        _CERTIFICATE_FIELDS_WITH_CHAIN,
    ):
        return None
    issuer = value["issuer"]
    fingerprint = value["fingerprint_sha256"]
    issued = _read_timestamp(value["issued_at"])
    expires = _read_timestamp(value["expires_at"])
    if (
        not isinstance(issuer, str)
        or not 1 <= len(issuer) <= 200
        or issuer != issuer.strip()
        or not issuer.isprintable()
        or not isinstance(fingerprint, str)
        or not _FINGERPRINT.fullmatch(fingerprint)
        or checked is None
        or issued is None
        or expires is None
        or issued > checked
        or issued >= expires
    ):
        return None
    pem = value.get("fullchain_pem")
    chain = parse_public_chain(pem) if isinstance(pem, str) else ()
    if chain and chain[0].fingerprint(hashes.SHA256()).hex() != fingerprint:
        chain = ()
    return _Certificate(issuer, issued, expires, fingerprint, chain)


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate edge status field")
        result[key] = value
    return result


@lru_cache(maxsize=2)
def _decode_snapshot(raw: bytes) -> _Snapshot | None:
    try:
        snapshot = json.loads(raw, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(snapshot, dict)
        or snapshot.keys() != {"version", "checked_at", "domains"}
        or type(snapshot["version"]) is not int
        or snapshot["version"] != 1
        or not isinstance(snapshot["domains"], dict)
        or len(snapshot["domains"]) > _MAX_DOMAINS
    ):
        return None
    checked = _read_timestamp(snapshot["checked_at"])
    entries = {}
    for name, entry in snapshot["domains"].items():
        host = name.removeprefix("*.")
        if _public_hostname(host) != host:
            continue
        if isinstance(entry, dict) and entry.keys() == {"certificate", "renewal"}:
            entries[name] = (
                _certificate(entry["certificate"], checked),
                entry["renewal"] == "scheduled",
            )
        else:
            entries[name] = (None, False)
    return checked, entries


def _load_snapshot() -> _Snapshot | None:
    path = settings.DOMAIN_EDGE_HTTPS_STATUS_PATH
    if not path:
        return None
    try:
        flags = (
            os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(path, flags)
        try:
            file = os.fstat(fd)
            if not stat.S_ISREG(file.st_mode) or file.st_size > _MAX_BYTES:
                return None
            with os.fdopen(fd, "rb", closefd=False) as stream:
                content = stream.read(_MAX_BYTES + 1)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return None
    if len(content) > _MAX_BYTES:
        return None
    return _decode_snapshot(content)


def _find_entry(
    host: str, default_domain: bool
) -> tuple[datetime | None, _Entry] | None:
    checked, entries = _load_snapshot() or (None, {})
    entry = entries.get(host)
    if entry is None and any(
        _public_hostname(value.strip()) == host
        for value in settings.DOMAIN_EDGE_HTTPS_MANAGED_DOMAINS.split(",")
        if value.strip()
    ):
        return checked, (None, False)
    if entry is None and default_domain:
        entry = entries.get(f"*.{host.partition('.')[2]}")
    return (checked, entry) if entry is not None else None


def is_edge_https_managed(domain: str) -> bool:
    """Identify exact host ownership even when its status feed is unavailable."""
    host = _public_hostname(domain)
    return host is not None and _find_entry(host, default_domain=False) is not None


def _read_edge_https(
    domain: str, default_domain: bool
) -> tuple[EdgeHttpsStatus, tuple[x509.Certificate, ...]] | None:
    host = _public_hostname(domain)
    if not host:
        return None
    resolved = _find_entry(host, default_domain)
    if resolved is None:
        return None

    checked, entry = resolved
    certificate, scheduled = entry
    now = datetime.now(timezone.utc)
    if checked is None or checked > now or now - checked > _MAX_AGE or not certificate:
        return {
            "status": "unknown",
            "issuer": None,
            "issued_at": None,
            "expires_at": None,
            "fingerprint_sha256": None,
            "checked_at": checked,
            "renewal": "unknown",
            "has_public_certificate": False,
            "dns_names": [],
        }, ()

    chain = certificate.chain
    if chain and not certificate_covers_hostname(chain[0], host):
        chain = ()
    status: Literal["active", "expiring", "expired"] = "active"
    if certificate.expires_at <= now:
        status = "expired"
    elif certificate.expires_at - now <= _EXPIRING:
        status = "expiring"
    return {
        "status": status,
        "issuer": certificate.issuer,
        "issued_at": certificate.issued_at,
        "expires_at": certificate.expires_at,
        "fingerprint_sha256": certificate.fingerprint_sha256,
        "checked_at": checked,
        "renewal": "scheduled" if scheduled else "unknown",
        "has_public_certificate": bool(chain),
        "dns_names": certificate_dns_names(chain[0]) if chain else [],
    }, chain


def get_edge_https(
    domain: str, *, default_domain: bool = False
) -> EdgeHttpsStatus | None:
    """Exact ownership wins; default domains can use a one-label wildcard."""
    result = _read_edge_https(domain, default_domain)
    return result[0] if result else None


def get_edge_https_public_certificate(
    domain: str, *, default_domain: bool = False
) -> tuple[EdgeHttpsStatus | None, str | None]:
    """Return validated public material from the same snapshot as its status."""
    result = _read_edge_https(domain, default_domain)
    if result is None:
        return None, None
    status, chain = result
    return status, format_public_chain(chain) if chain else None
