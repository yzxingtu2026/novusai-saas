"""Public certificate metadata for deployment-managed tenant HTTPS."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes

from app.core.config import settings
from app.core.public_certificates import (
    MAX_PUBLIC_CHAIN_BYTES,
    certificate_covers_hostname,
    format_public_chain,
    parse_public_chain,
)


@lru_cache(maxsize=4)
def _parse_certificate(pem: bytes) -> tuple[x509.Certificate, ...]:
    return parse_public_chain(pem)


def _configured_chain() -> tuple[x509.Certificate, ...]:
    if not settings.MANAGED_HTTPS_CERTIFICATE_PATH:
        return ()
    path = Path(settings.MANAGED_HTTPS_CERTIFICATE_PATH)
    try:
        if not path.is_file():
            return ()
        with path.open("rb") as stream:
            return _parse_certificate(stream.read(MAX_PUBLIC_CHAIN_BYTES + 1))
    except (OSError, ValueError):
        return ()


def get_managed_https(domain: str, *, fingerprint_sha256: str | None = None) -> dict:
    """Report configured public PEM coverage, never infer it from database SSL rows.

    The deployment supplies the same public certificate served by its reverse
    proxy. This is configuration evidence; external TLS probes verify live use.
    No private key is read and no network request is made during serialization.
    """
    result = {
        "configured": False,
        "covered": False,
        "status": "unconfigured",
        "expires_at": None,
        "auto_renew": False,
        "has_public_certificate": False,
    }
    chain = _configured_chain()
    if not chain:
        return result
    cert = chain[0]
    result["configured"] = True
    result["covered"] = certificate_covers_hostname(cert, domain)
    result["expires_at"] = cert.not_valid_after_utc
    now = datetime.now(timezone.utc)
    if not result["covered"] or now < cert.not_valid_before_utc:
        return result
    if now >= cert.not_valid_after_utc:
        result["status"] = "expired"
    elif cert.not_valid_after_utc - now <= timedelta(days=30):
        result["status"] = "expiring"
    else:
        result["status"] = "active"
    result["has_public_certificate"] = now < cert.not_valid_after_utc and (
        fingerprint_sha256 is None
        or cert.fingerprint(hashes.SHA256()).hex() == fingerprint_sha256
    )
    result["auto_renew"] = settings.MANAGED_HTTPS_AUTO_RENEW
    return result


def get_managed_https_public_certificate(
    domain: str, *, fingerprint_sha256: str | None = None
) -> str | None:
    """Return the configured, valid public chain covering this default domain."""
    chain = _configured_chain()
    if not chain:
        return None
    cert = chain[0]
    now = datetime.now(timezone.utc)
    if (
        not cert.not_valid_before_utc <= now < cert.not_valid_after_utc
        or not certificate_covers_hostname(cert, domain)
        or (
            fingerprint_sha256 is not None
            and cert.fingerprint(hashes.SHA256()).hex() != fingerprint_sha256
        )
    ):
        return None
    return format_public_chain(chain)
