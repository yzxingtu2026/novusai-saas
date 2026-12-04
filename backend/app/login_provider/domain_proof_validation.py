"""Pure validation for WeCom domain proof upload payloads."""

from __future__ import annotations

import base64
import binascii
import re

MAX_PROOF_BYTES = 512
MAX_PROOF_BASE64_LENGTH = ((MAX_PROOF_BYTES + 2) // 3) * 4
MAX_PROOF_FILENAME_LENGTH = 78
_FILENAME = re.compile(r"WW_verify_[0-9A-Za-z]{8,64}\.txt")
_PROOF_TEXT = re.compile(rb"[0-9A-Za-z_-]+(?:\r?\n)?")


class InvalidDomainProof(ValueError):
    def __init__(self, *, filename: bool = False):
        self.filename = filename


def valid_proof_filename(filename: str) -> bool:
    return bool(_FILENAME.fullmatch(filename))


def validate_proof_file(filename: str, content_base64: str) -> bytes:
    if not valid_proof_filename(filename):
        raise InvalidDomainProof(filename=True)
    try:
        content = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise InvalidDomainProof() from None
    if len(content) > MAX_PROOF_BYTES or not _PROOF_TEXT.fullmatch(content):
        raise InvalidDomainProof()
    return content
