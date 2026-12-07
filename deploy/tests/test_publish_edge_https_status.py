"""Verify the public edge snapshot and the boundary around cron evidence."""

from __future__ import annotations

import json
import os
import ssl
import sys
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deploy import publish_edge_https_status as publisher  # noqa: E402

CRON_COMMAND = "/usr/bin/python3 /srv/ops/renew.py scheduled >/dev/null 2>&1"
CRON_SHA256 = sha256(CRON_COMMAND.encode()).hexdigest()
SCHEDULED_JOB = {"cron_file": "edge-renewal", "command": CRON_COMMAND}
LEAF = b"verified leaf DER"
INTERMEDIATE = b"verified intermediate DER"
LEAF_PEM = ssl.DER_cert_to_PEM_cert(LEAF)
INTERMEDIATE_PEM = ssl.DER_cert_to_PEM_cert(INTERMEDIATE)
MALFORMED_PEM = "-----BEGIN CERTIFICATE-----\n!invalid!\n-----END CERTIFICATE-----\n"
CERTIFICATE = {
    "issuer": "Example CA",
    "issued_at": "2026-04-09T04:00:00Z",
    "expires_at": "2026-07-08T04:00:00Z",
    "fingerprint_sha256": "f" * 64,
}
PUBLIC_CERTIFICATE = {**CERTIFICATE, "fullchain_pem": LEAF_PEM}


@pytest.mark.structural
@pytest.mark.parametrize(
    ("scope", "probe"),
    [
        ("*.example.test", "example.test"),
        ("*.example.test", "two.labels.example.test"),
        ("edge.example.test", "another.example.test"),
        ("*.sub.*.test", "edge.example.test"),
        ("edge.example.test", "https://edge.example.test"),
        ("192.0.2.2", "192.0.2.2"),
    ],
)
def test_requires_explicit_probe_inside_scope(scope, probe):
    with pytest.raises(ValueError):
        publisher.parse_scopes({"scopes": {scope: {"probe_host": probe}}})


@pytest.mark.structural
@pytest.mark.parametrize(
    "renewal",
    [
        {"cron_file": "/etc/cron.d/edge-renewal", "command": CRON_COMMAND},
        {"cron_file": "../key", "command": CRON_COMMAND},
        {"cron_file": "edge-renewal", "command": f"{CRON_COMMAND}\nextra"},
        {"cron_file": "edge-renewal", "command": f"{CRON_COMMAND}%extra"},
        {"cron_file": "edge-renewal", "command_sha256": "invalid-hash"},
        {**SCHEDULED_JOB, "command_sha256": CRON_SHA256},
    ],
)
def test_cron_configuration_can_only_reference_safe_job_names(renewal):
    scopes = {
        "edge.example.test": {"probe_host": "edge.example.test", "renewal": renewal}
    }
    with pytest.raises(ValueError, match="invalid renewal job"):
        publisher.parse_scopes({"scopes": scopes})


@pytest.mark.structural
def test_command_and_hash_configurations_resolve_to_same_job():
    assert publisher.parse_renewal_job(SCHEDULED_JOB) == publisher.parse_renewal_job(
        {"cron_file": "edge-renewal", "command_sha256": CRON_SHA256}
    )


@pytest.mark.structural
def test_requires_complete_renewal_receipt_configuration(tmp_path):
    with pytest.raises(ValueError, match="incomplete renewal success receipt"):
        publisher.parse_renewal_job(
            {**SCHEDULED_JOB, "success_log": str(tmp_path / "renewal.log")}
        )


@pytest.mark.structural
@pytest.mark.parametrize("values", [[], [" "], ["working", 2], ["working"] * 9, 2])
def test_rejects_invalid_renewal_success_values(tmp_path, values):
    with pytest.raises(ValueError, match="invalid renewal success receipt"):
        publisher.parse_renewal_job(
            {
                **SCHEDULED_JOB,
                "success_log": str(tmp_path / "renewal.log"),
                "success_field": "status",
                "success_value": values,
            }
        )


@pytest.mark.behavioral
@pytest.mark.parametrize(
    ("contents", "accepted"),
    [
        (f"SHELL=/bin/sh\n5 4 * * * root {CRON_COMMAND}\n", True),
        (f"*/5 8-17 * * 1,3,5 root {CRON_COMMAND}\n", True),
        (f"# 5 4 * * * root {CRON_COMMAND}\n", False),
        (f"65 4 * * * root {CRON_COMMAND}\n", False),
        (f"5 0-33 * * * root {CRON_COMMAND}\n", False),
        (f"*/0 4 * * * root {CRON_COMMAND}\n", False),
        (f"5 4 * * * daemon {CRON_COMMAND}\n", False),
        (f"5 4 * * * root {CRON_COMMAND} || /bin/false\n", False),
        (f"5 4 * * * root {CRON_COMMAND}", False),
    ],
)
def test_cron_evidence_requires_an_active_root_entry(contents, accepted):
    assert publisher.accepted_cron_text(contents, CRON_SHA256) is accepted


@pytest.mark.behavioral
def test_tls_probe_uses_verified_sni_and_extracts_the_leaf(monkeypatch):
    host = "edge.example.test"
    der = b"test leaf bytes"
    certificate = {
        "issuer": ((("commonName", "Example CA"),),),
        "notBefore": "Apr  9 04:00:00 2026 GMT",
        "notAfter": "Jul  8 04:00:00 2026 GMT",
        "subjectAltName": (("DNS", "*.Example.Test"), ("IP Address", "192.0.2.2")),
    }
    calls = []
    connection = object()

    def connect(address, *, timeout):
        calls.append((address, timeout))
        return nullcontext(connection)

    def wrap_socket(value, *, server_hostname):
        calls.append((value, server_hostname))
        return nullcontext(
            SimpleNamespace(
                getpeercert=lambda *, binary_form=False: (
                    der if binary_form else certificate
                )
            )
        )

    monkeypatch.setattr(publisher.socket, "create_connection", connect)
    metadata, dns_names, verified_chain, served_chain = publisher.probe_certificate(
        SimpleNamespace(wrap_socket=wrap_socket), host, loopback=True
    )
    assert calls == [(("127.0.0.1", 443), 5), (connection, host)]
    assert metadata == {**CERTIFICATE, "fingerprint_sha256": sha256(der).hexdigest()}
    assert dns_names == {"*.example.test"}
    assert verified_chain == (der,)
    assert served_chain == (der,)


@pytest.mark.behavioral
def test_only_uses_a_verified_chain_starting_at_the_handshake_leaf():
    modern_tls = SimpleNamespace(get_verified_chain=lambda: [LEAF, INTERMEDIATE])
    legacy_certificates = [
        SimpleNamespace(public_bytes=lambda: LEAF_PEM),
        SimpleNamespace(public_bytes=lambda: INTERMEDIATE_PEM),
    ]
    legacy_tls = SimpleNamespace(
        _sslobj=SimpleNamespace(get_verified_chain=lambda: legacy_certificates)
    )
    different_leaf = SimpleNamespace(get_verified_chain=lambda: [INTERMEDIATE, LEAF])

    assert publisher.tls_der_chain(modern_tls, LEAF) == (LEAF, INTERMEDIATE)
    assert publisher.tls_der_chain(legacy_tls, LEAF) == (LEAF, INTERMEDIATE)
    assert publisher.tls_der_chain(different_leaf, LEAF) == (LEAF,)


@pytest.mark.behavioral
@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        (LEAF_PEM + INTERMEDIATE_PEM, LEAF_PEM + INTERMEDIATE_PEM),
        (INTERMEDIATE_PEM + LEAF_PEM, LEAF_PEM),
        (LEAF_PEM + ssl.DER_cert_to_PEM_cert(b"unrelated DER"), LEAF_PEM),
        (LEAF_PEM + INTERMEDIATE_PEM + LEAF_PEM, LEAF_PEM),
        (LEAF_PEM + "extra file content\n", LEAF_PEM),
        (LEAF_PEM + INTERMEDIATE_PEM + "-----BEGIN PRIVATE KEY-----\n", LEAF_PEM),
        ("-----BEGIN PRIVATE KEY-----\n", LEAF_PEM),
        (LEAF_PEM + INTERMEDIATE_PEM + MALFORMED_PEM, LEAF_PEM),
        ("\n" * (publisher.MAX_PEM_SIZE + 1), LEAF_PEM),
        ("", LEAF_PEM),
    ],
    ids=[
        "matching-chain",
        "wrong-leaf",
        "unrelated-certificate",
        "trailing-certificate",
        "trailing-text",
        "trailing-private-key-header",
        "private-key-header",
        "malformed-certificate-block",
        "oversize",
        "empty",
    ],
)
def test_file_exports_only_matching_public_chain(tmp_path, contents, expected):
    path = tmp_path / "fullchain.pem"
    path.write_bytes(contents.encode())
    chain = (LEAF, INTERMEDIATE)
    assert publisher.public_certificate_pem(path, chain, chain) == expected


@pytest.mark.behavioral
def test_omits_the_served_trust_root_when_the_verifier_used_an_alternate(tmp_path):
    path = tmp_path / "fullchain.pem"
    served_root = b"served cross-signed root"
    trusted_root = b"verifier trust root"
    path.write_bytes(
        (LEAF_PEM + INTERMEDIATE_PEM + ssl.DER_cert_to_PEM_cert(served_root)).encode()
    )
    assert (
        publisher.public_certificate_pem(
            path, (LEAF, INTERMEDIATE, trusted_root), (LEAF, INTERMEDIATE, served_root)
        )
        == LEAF_PEM + INTERMEDIATE_PEM
    )


@pytest.mark.behavioral
def test_successful_snapshot_includes_the_matching_configured_chain(
    tmp_path, monkeypatch
):
    host = "valid.example.test"
    path = tmp_path / "fullchain.pem"
    path.write_bytes((LEAF_PEM + INTERMEDIATE_PEM).replace("\n", "\r\n").encode())
    scopes = publisher.parse_scopes(
        {"scopes": {host: {"probe_host": host, "public_certificate_file": str(path)}}}
    )
    monkeypatch.setattr(
        publisher,
        "probe_certificate",
        lambda *_: (CERTIFICATE, {host}, (LEAF, INTERMEDIATE), (LEAF, INTERMEDIATE)),
    )

    certificate = publisher.collect_snapshot(scopes)["domains"][host]["certificate"]
    assert certificate == {**CERTIFICATE, "fullchain_pem": LEAF_PEM + INTERMEDIATE_PEM}


@pytest.mark.behavioral
def test_snapshot_keeps_failed_scopes_without_renewal_claims(monkeypatch):
    scopes = publisher.parse_scopes(
        {
            "scopes": {
                "*.example.test": {
                    "probe_host": "valid.example.test",
                    "verify_loopback": True,
                    "renewal": SCHEDULED_JOB,
                },
                "broken.example.test": {
                    "probe_host": "broken.example.test",
                    "renewal": SCHEDULED_JOB,
                },
                "*.exact-only.test": {
                    "probe_host": "valid.exact-only.test",
                    "renewal": SCHEDULED_JOB,
                },
                "mismatch.example.test": {
                    "probe_host": "mismatch.example.test",
                    "verify_loopback": True,
                    "renewal": SCHEDULED_JOB,
                },
                "public.example.test": {"probe_host": "public.example.test"},
            }
        }
    )
    attempted = []
    jobs = []

    def probe(context, host, *, loopback=False):
        assert context.check_hostname
        assert context.verify_mode == ssl.CERT_REQUIRED
        attempted.append((host, loopback))
        if host == "broken.example.test":
            raise ssl.SSLCertVerificationError("should never become public metadata")
        if loopback and host == "mismatch.example.test":
            wrong_cert = {**CERTIFICATE, "fingerprint_sha256": "a" * 64}
            return wrong_cert, {host}, (LEAF,), (LEAF,)
        return CERTIFICATE, {"*.example.test", host}, (LEAF,), (LEAF,)

    def installed(job):
        jobs.append(job)
        return True

    monkeypatch.setattr(publisher, "probe_certificate", probe)
    monkeypatch.setattr(publisher, "cron_daemon_active", lambda: True)
    monkeypatch.setattr(publisher, "installed_cron_job", installed)

    snapshot = publisher.collect_snapshot(scopes)
    assert attempted == [
        ("valid.example.test", False),
        ("valid.example.test", True),
        ("broken.example.test", False),
        ("valid.exact-only.test", False),
        ("mismatch.example.test", False),
        ("mismatch.example.test", True),
        ("public.example.test", False),
    ]
    assert jobs == [publisher.RenewalJob("edge-renewal", CRON_SHA256)]
    assert snapshot["version"] == 1
    assert snapshot["checked_at"].endswith("Z")
    missing = {"certificate": None, "renewal": "unknown"}
    assert snapshot["domains"] == {
        "*.example.test": {"certificate": PUBLIC_CERTIFICATE, "renewal": "scheduled"},
        "broken.example.test": missing,
        "*.exact-only.test": missing,
        "mismatch.example.test": missing,
        "public.example.test": {
            "certificate": PUBLIC_CERTIFICATE,
            "renewal": "unknown",
        },
    }


@pytest.mark.behavioral
@pytest.mark.parametrize(("daemon", "installed"), [(True, False), (False, True)])
def test_renewal_requires_both_daemon_and_installed_job(monkeypatch, daemon, installed):
    host = "valid.example.test"
    scopes = publisher.parse_scopes(
        {"scopes": {host: {"probe_host": host, "renewal": SCHEDULED_JOB}}}
    )
    monkeypatch.setattr(
        publisher,
        "probe_certificate",
        lambda *_: (CERTIFICATE, {host}, (LEAF,), (LEAF,)),
    )
    monkeypatch.setattr(publisher, "cron_daemon_active", lambda: daemon)
    monkeypatch.setattr(publisher, "installed_cron_job", lambda _: installed)

    assert publisher.collect_snapshot(scopes)["domains"] == {
        host: {"certificate": PUBLIC_CERTIFICATE, "renewal": "unknown"}
    }


@pytest.mark.behavioral
def test_recent_success_requires_latest_matching_record_and_fresh_timestamp(tmp_path):
    path = tmp_path / "renewal.log"
    receipt = publisher.RenewalReceipt(path, "status", ("installed",))
    installed = '{"status":"installed","tls_accepted":2}\n'
    path.write_text(installed, encoding="utf-8")
    assert publisher.recent_success(receipt)

    path.write_text(
        installed + "edge_only_reader_topology_mismatch\n", encoding="utf-8"
    )
    assert not publisher.recent_success(receipt)

    now = datetime.now(timezone.utc)
    stale = (now - timedelta(hours=37)).timestamp()
    path.write_text(installed, encoding="utf-8")
    os.utime(path, (stale, stale))
    assert not publisher.recent_success(receipt)

    root_receipt = publisher.RenewalReceipt(path, "state", ("production_tls_verified",))
    latest = {"state": "production_tls_verified", "at": now.isoformat()}
    path.write_text(json.dumps(latest), encoding="utf-8")
    assert publisher.recent_success(root_receipt)
    latest["at"] = (now - timedelta(hours=37)).isoformat()
    path.write_text(json.dumps(latest), encoding="utf-8")
    assert not publisher.recent_success(root_receipt)


@pytest.mark.behavioral
def test_design_receipt_accepts_all_success_states_and_rejects_last_failure(tmp_path):
    path = tmp_path / "renewal-cron.log"
    values = ["already_active", "renewed_certificate_active", "live_path_verified"]
    job = publisher.parse_renewal_job(
        {
            **SCHEDULED_JOB,
            "success_log": str(path),
            "success_field": "status",
            "success_value": values,
        }
    )
    assert job is not None and job.success is not None
    for status in values:
        path.write_text(
            json.dumps({"mode": "renew", "status": status}) + "\n", encoding="utf-8"
        )
        assert publisher.recent_success(job.success)

    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"mode":"renew","status":"failed"}\n')
    assert not publisher.recent_success(job.success)


@pytest.mark.behavioral
def test_configured_receipt_distinguishes_a_registered_job_from_health(
    tmp_path, monkeypatch
):
    host = "valid.example.test"
    path = tmp_path / "renewal.log"
    job = {
        **SCHEDULED_JOB,
        "success_log": str(path),
        "success_field": "status",
        "success_value": "installed",
    }
    scopes = publisher.parse_scopes(
        {"scopes": {host: {"probe_host": host, "renewal": job}}}
    )
    monkeypatch.setattr(
        publisher,
        "probe_certificate",
        lambda *_: (CERTIFICATE, {host}, (LEAF,), (LEAF,)),
    )
    monkeypatch.setattr(publisher, "cron_daemon_active", lambda: True)
    monkeypatch.setattr(publisher, "installed_cron_job", lambda _: True)

    assert publisher.collect_snapshot(scopes)["domains"][host]["renewal"] == "unknown"
    path.write_text('{"status":"installed"}\n', encoding="utf-8")
    assert publisher.collect_snapshot(scopes)["domains"][host]["renewal"] == "scheduled"


@pytest.mark.behavioral
def test_atomic_output_replaces_old_metadata_and_cleans_failed_write(
    tmp_path, monkeypatch
):
    destination = tmp_path / "https-status.json"
    destination.write_text('{"version":0}', encoding="utf-8")
    updated = {"version": 1, "domains": {"example.test": {"renewal": "unknown"}}}
    publisher.write_snapshot(destination, updated)
    assert json.loads(destination.read_bytes()) == updated

    def fail_replace(source, target):
        assert source.parent == target.parent == tmp_path
        assert source != target
        raise OSError("replace failed")

    monkeypatch.setattr(publisher.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        publisher.write_snapshot(destination, {"version": 2})
    assert json.loads(destination.read_bytes()) == updated
    assert set(tmp_path.iterdir()) == {destination}
