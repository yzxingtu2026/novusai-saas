"""Discover the HTTPS origin of a private Qiniu bucket."""

from __future__ import annotations

import re

import anyio
import httpx

from app.core.i18n import _
from app.exceptions import StorageConfigError

_REGION_QUERY_URL = "https://uc.qiniuapi.com/v4/query"
_REGION_QUERY_TIMEOUT = 5.0
_REGION_QUERY_RETRY_TIMEOUT = 2.0
_REGION_QUERY_RETRY_DELAY = 0.15
_RETRYABLE_REGION_STATUSES = {408, 500, 502, 503, 504}
_ORIGIN_HOST = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+qiniucs\.com",
    re.IGNORECASE | re.ASCII,
)


def _origin_from_regions(payload: object) -> str | None:
    hosts = payload.get("hosts") if isinstance(payload, dict) else None
    if not isinstance(hosts, list) or not hosts or not isinstance(hosts[0], dict):
        return None
    endpoints = hosts[0].get("io_src")
    if not isinstance(endpoints, dict):
        return None
    for field in ("domains", "old"):
        domains = endpoints.get(field)
        if not isinstance(domains, list):
            continue
        for host in domains:
            if (
                isinstance(host, str)
                and len(host) <= 253
                and _ORIGIN_HOST.fullmatch(host)
            ):
                return f"https://{host.lower()}"
    return None


async def discover_qiniu_origin(access_key: str, bucket_name: str) -> str:
    """Use the same region and io_src fields as Qiniu's native Go downloader."""
    try:
        async with httpx.AsyncClient(
            timeout=_REGION_QUERY_TIMEOUT, follow_redirects=False, trust_env=False
        ) as client:
            for attempt, timeout in enumerate(
                (_REGION_QUERY_TIMEOUT, _REGION_QUERY_RETRY_TIMEOUT)
            ):
                if attempt:
                    await anyio.sleep(_REGION_QUERY_RETRY_DELAY)
                try:
                    with anyio.fail_after(timeout):
                        response = await client.get(
                            _REGION_QUERY_URL,
                            params={"ak": access_key, "bucket": bucket_name},
                        )
                    response.raise_for_status()
                except (
                    TimeoutError,
                    httpx.TimeoutException,
                    httpx.NetworkError,
                    httpx.RemoteProtocolError,
                ):
                    continue
                except httpx.HTTPStatusError as exc:
                    if (
                        exc.response.status_code in _RETRYABLE_REGION_STATUSES
                        and "Retry-After" not in exc.response.headers
                    ):
                        continue
                    raise

                origin = _origin_from_regions(response.json())
                if origin is not None:
                    return origin
                break
    except (httpx.HTTPError, ValueError):
        pass

    raise StorageConfigError(
        message=_("config.storage.qiniu_origin_unavailable"),
        data={"reason": "qiniu_origin_unavailable"},
    )
