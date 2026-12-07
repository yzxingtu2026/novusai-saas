"""Read a single operator-approved ingress key from the API-only projection."""

import os
import re
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization

from app.core.config import settings
from app.core.public_certificates import parse_public_chain

_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_MAX_KEY_BYTES = 32 * 1024


@contextmanager
def _open_projected_key(fingerprint: str) -> Iterator[BinaryIO | None]:
    store = Path(settings.DOMAIN_EDGE_HTTPS_PRIVATE_KEY_DIR)
    if (
        os.name != "posix"
        or not store.is_absolute()
        or not _FINGERPRINT.fullmatch(fingerprint)
    ):
        yield None
        return
    with ExitStack() as handles:
        stream = None
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            directory = os.open(store, flags | os.O_DIRECTORY)
            handles.callback(os.close, directory)
            root = os.fstat(directory)
            if root.st_uid == 0 and stat.S_IMODE(root.st_mode) == 0o750:
                key = os.open(f"{fingerprint}.pem", flags, dir_fd=directory)
                handles.callback(os.close, key)
                info = os.fstat(key)
                if (
                    stat.S_ISREG(info.st_mode)
                    and stat.S_IMODE(info.st_mode) == 0o640
                    and info.st_uid == 0
                    and info.st_gid == root.st_gid
                    and info.st_nlink == 1
                    and 0 < info.st_size <= _MAX_KEY_BYTES
                ):
                    stream = handles.enter_context(os.fdopen(key, "rb", closefd=False))
        except (OSError, ValueError):
            pass
        yield stream


def has_projected_key(fingerprint: str) -> bool:
    with _open_projected_key(fingerprint) as stream:
        return stream is not None


def get_matching_projected_key(fingerprint: str, certificate: str) -> str | None:
    """Return normalized PEM only if its public key matches the observed leaf."""
    try:
        with _open_projected_key(fingerprint) as stream:
            if stream is None:
                return None
            data = stream.read(_MAX_KEY_BYTES + 1)
        if len(data) > _MAX_KEY_BYTES:
            return None
        chain = parse_public_chain(certificate)
        if not chain:
            return None
        key = serialization.load_pem_private_key(data, password=None)
        encoding = serialization.Encoding.DER
        public_format = serialization.PublicFormat.SubjectPublicKeyInfo
        leaf_key = chain[0].public_key().public_bytes(encoding, public_format)
        if key.public_key().public_bytes(encoding, public_format) != leaf_key:
            return None
        return key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        return None
