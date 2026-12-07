"""Verify the private projection against generated certificates and local files."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from deploy import publish_edge_https_private_keys as exporter

SHORT = "e.example.test"
WILDCARD = "*.base.example.test"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
POSIX = pytest.mark.skipif(
    os.name != "posix", reason="requires Linux ownership and modes"
)
ROOT = pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0,
    reason="requires root in isolated Linux",
)


def _generate(names, *, ended=False):
    key = ec.generate_private_key(ec.SECP256R1())
    identity = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    leaf = (
        x509.CertificateBuilder()
        .subject_name(identity)
        .issuer_name(identity)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=2))
        .not_valid_after(NOW + timedelta(days=-1 if ended else 30))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(name) for name in names]), False
        )
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    return leaf, pem


def _source(path, names, *, ended=False):
    path.mkdir()
    fullchain = path / "fullchain.pem"
    private_key = path / "privkey.pem"
    leaf, key = _generate(names, ended=ended)
    fullchain.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    fullchain.chmod(0o644)
    private_key.write_bytes(key)
    private_key.chmod(0o600)
    return exporter.Source(fullchain, private_key), leaf


def _fingerprint(leaf):
    return leaf.fingerprint(hashes.SHA256()).hex()


def _observation(leaf):
    return {"certificate": {"fingerprint_sha256": _fingerprint(leaf)}}


def _status(path, *, domains, age=0):
    data = {
        "version": 1,
        "checked_at": (NOW - timedelta(minutes=age)).isoformat(),
        "domains": domains,
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o644)
    return path


@pytest.mark.structural
def test_config_only_accepts_a_declared_scope_and_a_named_certificate_pair(tmp_path):
    source, _ = _source(tmp_path / "edge", ["*.example.test"])
    options = {
        "api_gid": 10001,
        "scopes": {
            SHORT: {
                "fullchain": str(source.fullchain),
                "private_key": str(source.private_key),
            }
        },
    }
    assert exporter.parse_config(options) == (10001, {SHORT: source})
    with pytest.raises(ValueError, match="configuration"):
        exporter.parse_config({**options, "api_gid": True})
    with pytest.raises(ValueError, match="scope"):
        exporter.parse_config(
            {**options, "scopes": {"*.*.example.test": options["scopes"][SHORT]}}
        )
    options["scopes"][SHORT]["private_key"] = str(tmp_path / "other.key")
    with pytest.raises(ValueError, match="source path"):
        exporter.parse_config(options)


@pytest.mark.behavioral
@pytest.mark.parametrize("age", [-1, 11])
def test_future_and_stale_observation_are_not_accepted(tmp_path, age):
    status = _status(tmp_path / "status.json", domains={SHORT: {}}, age=age)
    assert exporter.observed_domains(json.loads(status.read_text()), NOW) == {}


@pytest.mark.behavioral
@POSIX
def test_projection_opens_keys_only_for_assigned_live_leaf(tmp_path):
    edge, alias_leaf = _source(tmp_path / "short", ["*.example.test", "example.test"])
    base, base_leaf = _source(tmp_path / "base", [WILDCARD, "base.example.test"])
    _, other_leaf = _source(tmp_path / "unrelated", ["unrelated.example.test"])
    status = _status(
        tmp_path / "edge.json",
        domains={
            SHORT: _observation(alias_leaf),
            WILDCARD: _observation(base_leaf),
            "unrelated.example.test": _observation(other_leaf),
        },
    )
    selected = exporter.collect_keys({SHORT: edge, WILDCARD: base}, status, NOW)
    assert set(selected) == {
        f"{_fingerprint(leaf)}.pem" for leaf in (alias_leaf, base_leaf)
    }
    for leaf in (alias_leaf, base_leaf):
        value = selected[f"{_fingerprint(leaf)}.pem"]
        assert value.startswith(b"-----BEGIN PRIVATE KEY-----")
        assert value.count(b"-----BEGIN") == 1
        key = serialization.load_pem_private_key(value, password=None)
        assert key.public_key().public_numbers() == leaf.public_key().public_numbers()
    assert b"PRIVATE KEY" not in status.read_bytes()


@pytest.mark.behavioral
@POSIX
@pytest.mark.parametrize(
    "case",
    ["wrong-certificate", "wrong-key", "not-a-wildcard", "expired", "unsafe-key-mode"],
)
def test_projection_fails_closed_on_nonmatching_pair(tmp_path, case):
    name = WILDCARD if case == "not-a-wildcard" else SHORT
    source, leaf = _source(tmp_path / "source", [SHORT], ended=case == "expired")
    observation = _observation(leaf)
    if case in {"wrong-certificate", "wrong-key"}:
        foreign, foreign_leaf = _source(tmp_path / "foreign", [SHORT])
        if case == "wrong-certificate":
            observation = _observation(foreign_leaf)
        else:
            source.private_key.write_bytes(foreign.private_key.read_bytes())
    if case == "unsafe-key-mode":
        source.private_key.chmod(0o644)
    assert exporter.matching_key(name, source, observation, NOW) is None


@pytest.mark.behavioral
@ROOT
def test_rotation_replaces_inode_prunes_old_projection_and_leaves_sources(tmp_path):
    gid = 10001
    root = tmp_path / "mounted"
    root.mkdir(mode=0o750)
    root.chmod(0o750)
    os.chown(root, 0, gid)
    old_source, old_leaf = _source(tmp_path / "old", [SHORT])
    new_source, new_leaf = _source(tmp_path / "new", [SHORT])
    old_name, new_name = (f"{_fingerprint(leaf)}.pem" for leaf in (old_leaf, new_leaf))
    status = _status(tmp_path / "edge.json", domains={SHORT: _observation(old_leaf)})
    with exporter.output_lock(root, gid):
        exporter.reconcile_output(
            root, gid, exporter.collect_keys({SHORT: old_source}, status, NOW)
        )
    old_projected = root / old_name

    unmanaged = root / "handoff.json"
    unmanaged.write_text("preserved", encoding="utf-8")
    untouched = {
        path: path.read_bytes()
        for source in (old_source, new_source)
        for path in (source.fullchain, source.private_key)
    }
    status = _status(status, domains={SHORT: _observation(new_leaf)})
    with old_projected.open("rb") as old_fd, exporter.output_lock(root, gid):
        exporter.reconcile_output(
            root, gid, exporter.collect_keys({SHORT: new_source}, status, NOW)
        )
        current = root / new_name
        info = current.stat()
        assert info.st_ino != os.fstat(old_fd.fileno()).st_ino
        assert os.fstat(old_fd.fileno()).st_nlink == 0
    assert (
        info.st_uid == 0 and info.st_gid == gid and stat.S_IMODE(info.st_mode) == 0o640
    )
    assert not old_projected.exists()
    assert unmanaged.read_text() == "preserved"
    assert all(path.read_bytes() == original for path, original in untouched.items())
    status = _status(status, domains={SHORT: _observation(new_leaf)}, age=20)
    with exporter.output_lock(root, gid):
        exporter.reconcile_output(
            root, gid, exporter.collect_keys({SHORT: new_source}, status, NOW)
        )
    assert not current.exists()
    assert {entry.name for entry in root.iterdir()} == {
        ".publish.lock",
        exporter.MARKER,
        "handoff.json",
    }


@pytest.mark.behavioral
@ROOT
def test_output_initialization_refuses_an_existing_unowned_key_directory(tmp_path):
    gid = 10001
    root = tmp_path / "unowned"
    root.mkdir(mode=0o750)
    root.chmod(0o750)
    os.chown(root, 0, gid)
    external = root / ("f" * 64 + ".pem")
    external.write_bytes(b"fixture file owned by another process")
    with (
        pytest.raises(ValueError, match="is not empty"),
        exporter.output_lock(root, gid),
    ):
        pytest.fail("unowned key directory accepted")
    assert external.read_bytes() == b"fixture file owned by another process"
