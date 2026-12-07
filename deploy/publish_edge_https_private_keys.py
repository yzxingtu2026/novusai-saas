#!/usr/bin/env python3
"""Project only matching live certificate keys into a protected API mount."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization

MAX_CONFIG_BYTES = 16 * 1024
MAX_STATUS_BYTES = 256 * 1024
MAX_PEM_BYTES = 32 * 1024
FRESH_FOR = timedelta(minutes=10)
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
SCOPE = re.compile(rf"(?:\*\.)?(?:{HOST_LABEL}\.)+{HOST_LABEL}")
FINGERPRINT = re.compile(r"[a-f0-9]{64}")
PROJECTED_FILE = re.compile(r"[a-f0-9]{64}\.pem")
TEMP_FILE = re.compile(r"\.key-export-[a-z0-9_]{8}\.tmp")
OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
MARKER = ".edge-key-projection-v1"


@dataclass(frozen=True)
class Source:
    fullchain: Path
    private_key: Path


def parse_config(document: object) -> tuple[int, dict[str, Source]]:
    if not isinstance(document, dict) or set(document) != {"api_gid", "scopes"}:
        raise ValueError("invalid private-key projection configuration")
    gid, scopes = document["api_gid"], document["scopes"]
    if (
        type(gid) is not int
        or not 0 < gid <= 2**31 - 1
        or not isinstance(scopes, dict)
        or not 1 <= len(scopes) <= 16
    ):
        raise ValueError("invalid private-key projection configuration")
    selected = {}
    for scope, value in scopes.items():
        if (
            not isinstance(scope, str)
            or len(scope) > 253
            or not SCOPE.fullmatch(scope)
            or scope.rpartition(".")[2].isdigit()
            or not isinstance(value, dict)
            or set(value) != {"fullchain", "private_key"}
            or not all(isinstance(path, str) for path in value.values())
        ):
            raise ValueError("invalid private-key projection scope")
        fullchain, key = Path(value["fullchain"]), Path(value["private_key"])
        if (
            not fullchain.is_absolute()
            or not key.is_absolute()
            or fullchain.name != "fullchain.pem"
            or key.name != "privkey.pem"
            or fullchain.parent != key.parent
        ):
            raise ValueError("invalid certificate source path")
        selected[scope] = Source(fullchain, key)
    return gid, selected


def safe_path(path: Path) -> Path:
    try:
        if path.is_absolute() and path.resolve() == path:
            return path
    except RuntimeError:
        pass
    raise ValueError("noncanonical private-key projection path")


def read_file(path: Path, maximum: int, *, private: bool) -> bytes:
    path = safe_path(path)
    descriptor = os.open(path, os.O_RDONLY | OPEN_FLAGS)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        permission_mask = 0o077 if private else 0o022
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_mode & permission_mask
            or not 0 < info.st_size <= maximum
        ):
            raise ValueError("unsafe projection input")
        raw = stream.read(maximum + 1)
    if not 0 < len(raw) <= maximum:
        raise ValueError("projection input size outside limits")
    return raw


def _unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate projection input field")
        result[name] = value
    return result


def observed_domains(document: object, now: datetime) -> dict:
    if (
        not isinstance(document, dict)
        or set(document) != {"version", "checked_at", "domains"}
        or type(document["version"]) is not int
        or document["version"] != 1
        or not isinstance(document["checked_at"], str)
        or not isinstance(document["domains"], dict)
    ):
        return {}
    try:
        checked = datetime.fromisoformat(document["checked_at"].replace("Z", "+00:00"))
        if (
            checked.utcoffset() != timedelta(0)
            or not timedelta(0) <= now - checked <= FRESH_FOR
        ):
            return {}
    except (OverflowError, ValueError):
        return {}
    return document["domains"]


def _covers_scope(leaf: x509.Certificate, scope: str) -> bool:
    alternatives = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    names = {
        name.lower() for name in alternatives.value.get_values_for_type(x509.DNSName)
    }
    if scope in names:
        return True
    return not scope.startswith("*.") and "*." + scope.partition(".")[2] in names


def matching_key(
    scope: str, source: Source, observed: object, now: datetime
) -> tuple[str, bytes] | None:
    if not isinstance(observed, dict) or not isinstance(
        observed.get("certificate"), dict
    ):
        return None
    fingerprint = observed["certificate"].get("fingerprint_sha256")
    if not isinstance(fingerprint, str) or not FINGERPRINT.fullmatch(fingerprint):
        return None
    try:
        fullchain = read_file(source.fullchain, MAX_PEM_BYTES, private=False)
        if b"PRIVATE KEY" in fullchain:
            return None
        leaf = x509.load_pem_x509_certificates(fullchain)[0]
        if (
            leaf.fingerprint(hashes.SHA256()).hex() != fingerprint
            or not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc
            or not _covers_scope(leaf, scope)
        ):
            return None
        raw = read_file(source.private_key, MAX_PEM_BYTES, private=True)
        key = serialization.load_pem_private_key(raw, password=None)
        encoding = serialization.Encoding.DER
        form = serialization.PublicFormat.SubjectPublicKeyInfo
        if key.public_key().public_bytes(
            encoding, form
        ) != leaf.public_key().public_bytes(encoding, form):
            return None
        return fingerprint, key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    except (
        OSError,
        ValueError,
        TypeError,
        UnsupportedAlgorithm,
        x509.ExtensionNotFound,
        x509.DuplicateExtension,
    ):
        return None


@contextmanager
def output_lock(root: Path, gid: int):
    import fcntl

    root = safe_path(root)
    info = root.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_gid != gid
        or stat.S_IMODE(info.st_mode) != 0o750
    ):
        raise ValueError("invalid private-key projection directory")
    locker = safe_path(root / ".publish.lock")
    fd = os.open(locker, os.O_RDWR | os.O_CREAT | OPEN_FLAGS, 0o600)
    with os.fdopen(fd, "r+b") as stream:
        state = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(state.st_mode)
            or state.st_uid != os.geteuid()
            or state.st_nlink != 1
            or stat.S_IMODE(state.st_mode) != 0o600
        ):
            raise ValueError("invalid private-key projection lock")
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        marker = root / MARKER
        if not marker.exists() and not marker.is_symlink():
            if set(root.iterdir()) != {locker}:
                raise ValueError("private-key projection directory is not empty")
            fd = os.open(
                marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | OPEN_FLAGS, 0o600
            )
            with os.fdopen(fd, "wb") as initialized:
                initialized.write(b"version=1\n")
        if read_file(marker, 32, private=True) != b"version=1\n":
            raise ValueError("invalid private-key projection marker")
        yield root


def write_key(path: Path, pem: bytes, gid: int) -> None:
    target = safe_path(path)
    if target.exists() and target.stat().st_nlink != 1:
        raise ValueError("private-key projection destination has multiple links")
    descriptor, name = tempfile.mkstemp(
        prefix=".key-export-", suffix=".tmp", dir=path.parent
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(pem)
            stream.flush()
            os.fchown(stream.fileno(), os.geteuid(), gid)
            os.fchmod(stream.fileno(), 0o640)
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def reconcile_output(root: Path, gid: int, selected: dict[str, bytes]) -> None:
    if any(not PROJECTED_FILE.fullmatch(name) for name in selected):
        raise ValueError("invalid private-key projection destination")
    for path in root.iterdir():
        managed = PROJECTED_FILE.fullmatch(path.name) or TEMP_FILE.fullmatch(path.name)
        if not managed or path.name in selected:
            continue
        info = path.lstat()
        if (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and info.st_gid in {0, gid}
            and stat.S_IMODE(info.st_mode) in {0o600, 0o640}
        ):
            path.unlink()
    for filename, key in selected.items():
        write_key(root / filename, key, gid)


def collect_keys(
    sources: dict[str, Source], status: Path, now: datetime
) -> dict[str, bytes]:
    try:
        document = json.loads(
            read_file(status, MAX_STATUS_BYTES, private=False),
            object_pairs_hook=_unique_fields,
        )
    except (OSError, ValueError, RecursionError):
        return {}
    domains = observed_domains(document, now)
    projected = {}
    for scope, source in sources.items():
        outcome = matching_key(scope, source, domains.get(scope), now)
        if outcome is not None:
            fingerprint, key = outcome
            projected[f"{fingerprint}.pem"] = key
    return projected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--status", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "posix" or os.geteuid() != 0:
        parser.exit(
            1, "Private-key projection requires the deployment host operator.\n"
        )
    try:
        document = json.loads(
            read_file(args.config, MAX_CONFIG_BYTES, private=True),
            object_pairs_hook=_unique_fields,
        )
        gid, sources = parse_config(document)
        source_paths = {
            path
            for item in sources.values()
            for path in (item.fullchain, item.private_key)
        }
        output = safe_path(args.output)
        if any(
            safe_path(path).is_relative_to(output)
            for path in {args.config, args.status, *source_paths}
        ):
            raise ValueError("projection inputs must be outside the output directory")
        with output_lock(args.output, gid) as root:
            selected = collect_keys(sources, args.status, datetime.now(timezone.utc))
            reconcile_output(root, gid, selected)
    except (OSError, ValueError, RecursionError):
        parser.exit(1, "Could not publish managed private keys.\n")
    print(json.dumps({"projected": len(selected)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
