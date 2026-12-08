"""Syntax and URL-role checks for Qiniu native file download domains."""

import re
from urllib.parse import urlsplit

_S3_HOST = re.compile(r"(?:[a-z0-9.-]+\.)?s3[.-][a-z0-9-]+\.qiniucs\.com\.?")
_CNAME_HOST = re.compile(r"(?:[a-z0-9-]+\.)?kodo\.[a-z0-9-]+\.qiniucloud\.net\.?")


def uses_qiniu_managed_origin(value: object, *, is_private: object) -> bool:
    """An empty domain selects native regional downloads only for private buckets."""
    return is_private is True and value in (None, "")


def qiniu_download_url_error(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return "qiniu_base_url_required"
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError:
        return "qiniu_base_url_required"
    if (
        not host
        or url.scheme not in {"http", "https"}
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or port == 0
        or any(char.isspace() for char in value)
    ):
        return "qiniu_base_url_required"
    if _S3_HOST.fullmatch(host):
        return "qiniu_s3_base_url"
    if _CNAME_HOST.fullmatch(host):
        return "qiniu_cname_base_url"
    return None
