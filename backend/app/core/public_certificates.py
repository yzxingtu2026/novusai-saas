"""Validate and format public X.509 certificate chains."""

import re
from collections.abc import Iterable

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from app.core.domains import normalize_hostname

MAX_PUBLIC_CHAIN_BYTES = 64 * 1024
_PEM_BLOCK = re.compile(
    rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+"
    rb"-----END CERTIFICATE-----"
)


def parse_public_chain(pem: str | bytes) -> tuple[x509.Certificate, ...]:
    """Accept only X.509 certificate PEM blocks and ASCII whitespace."""
    if len(pem) > MAX_PUBLIC_CHAIN_BYTES:
        return ()
    try:
        data = pem.encode("ascii") if isinstance(pem, str) else pem
        if _PEM_BLOCK.sub(b"", data).strip():
            return ()
        return tuple(
            x509.load_pem_x509_certificate(block.group())
            for block in _PEM_BLOCK.finditer(data)
        )
    except (UnicodeError, ValueError):
        return ()


def format_public_chain(chain: Iterable[x509.Certificate]) -> str:
    blocks = dict.fromkeys(cert.public_bytes(Encoding.PEM) for cert in chain)
    return b"".join(blocks).decode("ascii")


def certificate_dns_names(certificate: x509.Certificate) -> list[str]:
    try:
        san = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        )
    except (x509.ExtensionNotFound, x509.DuplicateExtension, ValueError):
        return []
    return san.value.get_values_for_type(x509.DNSName)


def certificate_covers_hostname(
    certificate: x509.Certificate, domain: str, *, allow_legacy_cn: bool = False
) -> bool:
    """Check exact or single-label wildcard DNS SAN coverage."""
    try:
        hostname = normalize_hostname(domain)
    except ValueError:
        return False
    try:
        names = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        if not allow_legacy_cn:
            return False
        names = [
            field.value
            for field in certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        ]
    for name in names:
        try:
            if name.startswith("*."):
                label, _dot, suffix = hostname.partition(".")
                if label and suffix == normalize_hostname(name[2:]):
                    return True
            elif hostname == normalize_hostname(name):
                return True
        except ValueError:
            continue
    return False
