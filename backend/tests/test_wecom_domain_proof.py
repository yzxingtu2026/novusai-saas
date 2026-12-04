from __future__ import annotations

import base64

import pytest

from app.login_provider.domain_proof_validation import (
    InvalidDomainProof,
    valid_proof_filename,
    validate_proof_file,
)


@pytest.mark.parametrize(
    "filename",
    [
        "WW_verify_12345678.txt",
        "WW_verify_AbCdEf0123456789.txt",
        "WW_verify_1234567890123456789012345678901234567890123456789012345678901234.txt",
    ],
)
def test_wecom_proof_filename_accepts_documented_shape(filename: str) -> None:
    assert valid_proof_filename(filename)


@pytest.mark.parametrize(
    "filename",
    [
        "verify_12345678.txt",
        "WW_verify_1234567.txt",
        "WW_verify_12345678.html",
        "WW_verify_12345678.txt/other",
        "WW_verify_12345678.txt?download=1",
    ],
)
def test_wecom_proof_filename_rejects_other_paths(filename: str) -> None:
    assert not valid_proof_filename(filename)


def test_wecom_proof_upload_preserves_original_bytes() -> None:
    original = b"verify-token\r\n"
    assert (
        validate_proof_file(
            "WW_verify_12345678.txt", base64.b64encode(original).decode("ascii")
        )
        == original
    )


@pytest.mark.parametrize(
    "filename,content",
    [
        ("bad.txt", b"value"),
        ("WW_verify_12345678.txt", b""),
        ("WW_verify_12345678.txt", b"x" * 513),
        ("WW_verify_12345678.txt", b"<html>placeholder</html>"),
        ("WW_verify_12345678.txt", b"\x00"),
    ],
)
def test_wecom_proof_upload_rejects_invalid_input(
    filename: str, content: bytes
) -> None:
    encoded = base64.b64encode(content).decode("ascii")
    with pytest.raises(InvalidDomainProof):
        validate_proof_file(filename, encoded)


def test_wecom_proof_upload_rejects_malformed_base64() -> None:
    with pytest.raises(InvalidDomainProof):
        validate_proof_file("WW_verify_12345678.txt", "%%%")
