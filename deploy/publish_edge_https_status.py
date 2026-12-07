#!/usr/bin/env python3
"""Publish a public HTTPS snapshot from trusted TLS and installed cron evidence.

The operator JSON contains a "scopes" object mapping exact DNS names or
single-label wildcards to a "probe_host", optional "verify_loopback" boolean,
optional Nginx "public_certificate_file", and optional "renewal" object
with the /etc/cron.d basename ("cron_file") and either the expected
"command" or its "command_sha256". Commands are never executed. A job
can require a recent structured "success_log" record by supplying its
"success_field" and one or more accepted strings in "success_value".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import tempfile
from base64 import b64decode
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO

CRON_DIRECTORY = Path("/etc/cron.d")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
CRON_FILENAME = re.compile(r"[A-Za-z0-9_-]+")
CRON_FIELD = re.compile(r"(\*|[0-9]{1,2})(?:-([0-9]{1,2}))?(?:/([0-9]{1,2}))?")
CRON_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
SHA256_HEX = re.compile(r"[a-f0-9]{64}")
LOG_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_INPUT_SIZE = 64 * 1024
MAX_PEM_SIZE = 32 * 1024
MAX_SUCCESS_AGE = timedelta(hours=36)
PEM_BEGIN = b"-----BEGIN CERTIFICATE-----"
PEM_END = b"-----END CERTIFICATE-----"
PEM_BODY = re.compile(rb"[A-Za-z0-9+/=]+")


@dataclass(frozen=True)
class RenewalReceipt:
    path: Path
    field: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class RenewalJob:
    cron_file: str
    command_sha256: str
    success: RenewalReceipt | None = None


@dataclass(frozen=True)
class Scope:
    probe_host: str
    verify_loopback: bool
    renewal: RenewalJob | None
    public_certificate_file: Path | None


def valid_host(host: object) -> bool:
    if not isinstance(host, str) or not 3 <= len(host) <= 253:
        return False
    labels = host.split(".")
    return (
        len(labels) >= 2
        and not labels[-1].isdigit()
        and all(DNS_LABEL.fullmatch(label) for label in labels)
    )


def parse_renewal_receipt(job: dict) -> RenewalReceipt | None:
    fields = {"success_log", "success_field", "success_value"}
    if not fields.intersection(job):
        return None
    if not fields.issubset(job):
        raise ValueError("incomplete renewal success receipt")
    log, field, value = job["success_log"], job["success_field"], job["success_value"]
    values = value if isinstance(value, list) else [value]
    if (
        not isinstance(log, str)
        or any(char in log for char in "\r\n\0")
        or not isinstance(field, str)
        or not LOG_FIELD.fullmatch(field)
        or not 1 <= len(values) <= 8
        or any(not isinstance(item, str) or not item.strip() for item in values)
    ):
        raise ValueError("invalid renewal success receipt")
    path = Path(log)
    if not path.is_absolute() or path.suffix.lower() not in {".log", ".json"}:
        raise ValueError("invalid renewal success receipt")
    return RenewalReceipt(path, field, tuple(values))


def parse_renewal_job(raw: object) -> RenewalJob | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {
        "cron_file",
        "command",
        "command_sha256",
        "success_log",
        "success_field",
        "success_value",
    }:
        raise ValueError("invalid renewal job")
    if ("command" in raw) == ("command_sha256" in raw):
        raise ValueError("invalid renewal job")
    cron_file = raw.get("cron_file")
    if not isinstance(cron_file, str) or not CRON_FILENAME.fullmatch(cron_file):
        raise ValueError("invalid renewal job")
    digest = raw.get("command_sha256")
    if "command" in raw:
        command = raw["command"]
        if (
            not isinstance(command, str)
            or not command.strip()
            or any(char in command for char in "\r\n\0%")
        ):
            raise ValueError("invalid renewal job")
        digest = hashlib.sha256(command.strip().encode()).hexdigest()
    if not isinstance(digest, str) or not SHA256_HEX.fullmatch(digest):
        raise ValueError("invalid renewal job")
    return RenewalJob(cron_file, digest, parse_renewal_receipt(raw))


def parse_public_certificate_file(raw: object) -> Path | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or any(char in raw for char in "\r\n\0"):
        raise ValueError("invalid public certificate path")
    path = Path(raw)
    if not path.is_absolute() or path.suffix.lower() not in {".pem", ".crt", ".cer"}:
        raise ValueError("invalid public certificate path")
    return path


def parse_scopes(config: object) -> dict[str, Scope]:
    if not isinstance(config, dict) or set(config) != {"scopes"}:
        raise ValueError("expected scopes object")
    scopes = config["scopes"]
    if not isinstance(scopes, dict) or not 1 <= len(scopes) <= 64:
        raise ValueError("invalid scopes object")
    result = {}
    for name, raw in scopes.items():
        if (
            not isinstance(name, str)
            or not valid_host(name.removeprefix("*."))
            or not isinstance(raw, dict)
            or set(raw)
            - {"probe_host", "verify_loopback", "renewal", "public_certificate_file"}
        ):
            raise ValueError("invalid scope")
        host, local = raw.get("probe_host"), raw.get("verify_loopback", False)
        if not valid_host(host) or not isinstance(local, bool):
            raise ValueError("invalid scope probe")
        matches = (
            host.partition(".")[2] == name[2:]
            if name.startswith("*.")
            else host == name
        )
        if not matches:
            raise ValueError("probe must match configured scope")
        result[name] = Scope(
            host,
            local,
            parse_renewal_job(raw.get("renewal")),
            parse_public_certificate_file(raw.get("public_certificate_file")),
        )
    return result


def cron_daemon_active() -> bool:
    for unit in ("cron.service", "crond.service"):
        try:
            result = subprocess.run(
                ["/usr/bin/systemctl", "is-active", "--quiet", unit],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode == 0:
            return True
    return False


def valid_cron_field(field: str, minimum: int, maximum: int) -> bool:
    for item in field.split(","):
        match = CRON_FIELD.fullmatch(item)
        if match is None:
            return False
        start, end, step = match.groups()
        if step is not None and (int(step) < 1 or (start != "*" and end is None)):
            return False
        if start == "*":
            if end is not None:
                return False
        elif not minimum <= int(start) <= (int(end) if end else int(start)) <= maximum:
            return False
    return True


def accepted_cron_text(contents: str, expected_command_sha256: str) -> bool:
    if not contents.endswith("\n") or any(char in contents for char in "\r\0"):
        return False
    for line in contents.splitlines():
        parts = line.strip().split(maxsplit=6)
        if (
            len(parts) == 7
            and parts[5] == "root"
            and "%" not in parts[6]
            and hashlib.sha256(parts[6].encode()).hexdigest() == expected_command_sha256
            and all(
                valid_cron_field(field, *bounds)
                for field, bounds in zip(parts[:5], CRON_RANGES, strict=True)
            )
        ):
            return True
    return False


def installed_cron_job(job: RenewalJob) -> bool:
    path = CRON_DIRECTORY / job.cron_file
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0
                or info.st_nlink != 1
                or info.st_mode & 0o022
            ):
                return False
            contents = stream.read(MAX_INPUT_SIZE + 1)
        if len(contents) > MAX_INPUT_SIZE:
            return False
        return accepted_cron_text(contents.decode("utf-8"), job.command_sha256)
    except (OSError, UnicodeDecodeError):
        return False


def recent_success(receipt: RenewalReceipt) -> bool:
    now = datetime.now(timezone.utc)
    try:
        descriptor = os.open(
            receipt.path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            modified = datetime.fromtimestamp(info.st_mtime, timezone.utc)
            if (
                not stat.S_ISREG(info.st_mode)
                or (
                    os.name == "posix"
                    and (info.st_uid != os.geteuid() or info.st_mode & 0o022)
                )
                or not timedelta(0) <= now - modified <= MAX_SUCCESS_AGE
            ):
                return False
            start = max(0, info.st_size - MAX_INPUT_SIZE)
            stream.seek(start)
            tail = stream.read(MAX_INPUT_SIZE)
        if start:
            tail = tail.partition(b"\n")[2]
        latest = json.loads(tail.rstrip().rpartition(b"\n")[2])
        if not isinstance(latest, dict):
            return False
        result = latest.get(receipt.field)
        if not isinstance(result, str) or result not in receipt.values:
            return False
        if "at" in latest:
            timestamp = latest["at"]
            if not isinstance(timestamp, str):
                return False
            recorded = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            return (
                recorded.tzinfo is not None
                and timedelta(0) <= now - recorded <= MAX_SUCCESS_AGE
            )
        return True
    except (OSError, ValueError, OverflowError, RecursionError):
        return False


def utc_string(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def certificate_date(value: str) -> str:
    return utc_string(
        datetime.fromtimestamp(ssl.cert_time_to_seconds(value), tz=timezone.utc)
    )


def tls_der_chain(
    tls: ssl.SSLSocket, leaf: bytes, *, verified: bool = True
) -> tuple[bytes, ...]:
    method = "get_verified_chain" if verified else "get_unverified_chain"
    try:
        get_chain = getattr(tls, method, None)
        if get_chain is not None:
            chain = tuple(get_chain())
        else:
            # CPython 3.10-3.12 only exposes this via the underlying TLS object.
            get_chain = getattr(getattr(tls, "_sslobj", None), method, None)
            chain = (
                tuple(
                    ssl.PEM_cert_to_DER_cert(cert.public_bytes())
                    for cert in get_chain()
                )
                if get_chain is not None
                else ()
            )
    except (OSError, ValueError):
        return (leaf,)
    return chain if chain and chain[0] == leaf else (leaf,)


def probe_certificate(
    context: ssl.SSLContext, host: str, *, loopback: bool = False
) -> tuple[dict[str, str], frozenset[str], tuple[bytes, ...], tuple[bytes, ...]]:
    address = "127.0.0.1" if loopback else host
    with (
        socket.create_connection((address, 443), timeout=5) as connection,
        context.wrap_socket(connection, server_hostname=host) as tls,
    ):
        certificate = tls.getpeercert()
        der = tls.getpeercert(binary_form=True)
        if not der:
            raise ValueError("leaf certificate unavailable")
        verified = tls_der_chain(tls, der)
        served = tls_der_chain(tls, der, verified=False)
    issuer = " / ".join(
        value
        for group in certificate["issuer"]
        for field, value in group
        if field in {"organizationName", "commonName"} and value
    )
    if not issuer:
        raise ValueError("leaf certificate metadata unavailable")
    metadata = {
        "issuer": issuer,
        "issued_at": certificate_date(certificate["notBefore"]),
        "expires_at": certificate_date(certificate["notAfter"]),
        "fingerprint_sha256": hashlib.sha256(der).hexdigest(),
    }
    dns_names = frozenset(
        value.lower()
        for field, value in certificate.get("subjectAltName", ())
        if field == "DNS"
    )
    return metadata, dns_names, verified, served


def read_pem_line(stream: BinaryIO) -> bytes:
    line = stream.readline(1025)
    if len(line) > 1024 or stream.tell() > MAX_PEM_SIZE:
        raise ValueError("PEM exceeds the size limit")
    return line


def read_pem_certificate(stream: BinaryIO) -> bytes:
    body = bytearray()
    while line := read_pem_line(stream):
        line = line.rstrip(b"\r\n")
        if line == PEM_END:
            return b64decode(body, validate=True)
        if not PEM_BODY.fullmatch(line):
            break
        body.extend(line)
    raise ValueError("expected a certificate PEM block")


def read_public_pem_chain(path: Path) -> tuple[bytes, ...]:
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(descriptor, "rb", buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PEM_SIZE:
            raise ValueError("invalid public certificate file")
        chain = []
        while line := read_pem_line(stream):
            if not line.strip():
                continue
            if line.rstrip(b"\r\n") != PEM_BEGIN:
                raise ValueError("expected a certificate PEM block")
            chain.append(read_pem_certificate(stream))
    return tuple(chain)


def matching_public_chain(
    configured: tuple[bytes, ...],
    verified: tuple[bytes, ...],
    served: tuple[bytes, ...],
) -> tuple[bytes, ...]:
    if configured == verified[: len(configured)]:
        return configured
    if configured != served:
        return ()
    # OpenSSL may replace a served trust root when building the verified chain.
    for index, cert in enumerate(verified[: len(configured)]):
        if configured[index] != cert:
            return verified[:index]
    return verified[: len(configured)]


def public_certificate_pem(
    path: Path | None,
    verified_chain: tuple[bytes, ...],
    served_chain: tuple[bytes, ...],
) -> str:
    chain = verified_chain[:1]
    if path is not None:
        with suppress(OSError, ValueError):
            configured = read_public_pem_chain(path)
            chain = (
                matching_public_chain(configured, verified_chain, served_chain) or chain
            )
    return "".join(ssl.DER_cert_to_PEM_cert(cert) for cert in chain)


def scope_certificate(
    context: ssl.SSLContext, name: str, scope: Scope
) -> dict[str, str] | None:
    try:
        metadata, dns_names, verified, served = probe_certificate(
            context, scope.probe_host
        )
        if name.startswith("*.") and name not in dns_names:
            return None
        if scope.verify_loopback:
            local, _, _, _ = probe_certificate(context, scope.probe_host, loopback=True)
            if local["fingerprint_sha256"] != metadata["fingerprint_sha256"]:
                return None
        return {
            **metadata,
            "fullchain_pem": public_certificate_pem(
                scope.public_certificate_file, verified, served
            ),
        }
    except (OSError, KeyError, ValueError, OverflowError):
        return None


def collect_snapshot(scopes: dict[str, Scope]) -> dict:
    context = ssl.create_default_context()
    active = any(scope.renewal for scope in scopes.values()) and cron_daemon_active()
    domains = {}
    for name, scope in scopes.items():
        certificate = scope_certificate(context, name, scope)
        scheduled = (
            certificate is not None
            and scope.renewal is not None
            and active
            and installed_cron_job(scope.renewal)
            and (scope.renewal.success is None or recent_success(scope.renewal.success))
        )
        domains[name] = {
            "certificate": certificate,
            "renewal": "scheduled" if scheduled else "unknown",
        }
    return {
        "version": 1,
        "checked_at": utc_string(datetime.now(timezone.utc)),
        "domains": domains,
    }


def write_snapshot(path: Path, snapshot: dict) -> None:
    data = (json.dumps(snapshot, sort_keys=True) + "\n").encode("utf-8")
    descriptor, name = tempfile.mkstemp(prefix=".https-status-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.config.resolve() == args.output.resolve():
            raise ValueError("config and output must differ")
        with args.config.open("rb") as config:
            data = config.read(MAX_INPUT_SIZE + 1)
        if len(data) > MAX_INPUT_SIZE:
            raise ValueError("configuration exceeds the size limit")
        scopes = parse_scopes(json.loads(data))
    except (OSError, ValueError, RecursionError):
        parser.exit(1, "Could not read HTTPS status configuration.\n")
    try:
        write_snapshot(args.output, collect_snapshot(scopes))
    except (OSError, ValueError):
        parser.exit(1, "Could not publish HTTPS status.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
