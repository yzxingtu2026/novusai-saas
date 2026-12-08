"""中文: 使用虚构对象和隔离传输验证七牛探测行为。
EN: Verify Kodo probe behavior with fictional objects and isolated transport.
"""

import asyncio
import logging
import socket
from types import SimpleNamespace

import httpx
import pytest

from app.core.i18n import _, get_locale, set_locale
from app.exceptions import StorageConfigError
from app.middleware.trace import trace_id_var
from app.services.system import storage_connection_probe_service as probes
from app.storage.base import StorageVisibility
from tests.test_storage_plugins import _load_plugin_driver_module

pytestmark = [pytest.mark.behavioral, pytest.mark.asyncio]

_PINNED_ADDRESS = "93.184.216.34"
_BOUND_HOST = "fixture.download.example"
_NATIVE_HOST = "fixture.origin.qiniucs.com"
_FIXTURE_TOKEN = "fictional-signature"
_TRACE = "b4912208-7b2f-45c8-8dd8-db2ec5568e74"


@pytest.mark.parametrize(
    ("host", "is_private"),
    [(_BOUND_HOST, True), (_BOUND_HOST, False), (_NATIVE_HOST, True)],
    ids=["custom-private", "custom-public", "native-private"],
)
@pytest.mark.parametrize(
    "failure",
    [
        None,
        "wrong_bytes",
        "too_large",
        "compressed",
        "missing",
        "redirect",
        "invalid_status",
        "blocked_address",
        "site_local_address",
        "ipv6_scope_id",
    ],
)
async def test_qiniu_probe_reads_current_key_and_confirms_cleanup(
    monkeypatch, caplog, host, is_private, failure
):
    driver_cls = _load_plugin_driver_module("qiniu-kodo").KodoStorageDriver
    driver = object.__new__(driver_cls)
    base_url = None if host == _NATIVE_HOST else f"https://{host}:8443/files"
    driver.bucket_name = "fixture-bucket"
    driver.base_url = base_url
    driver.is_private = is_private
    driver.prefix = "objects"
    driver._allow_private_endpoint = False
    driver._uses_s3_api_base_url = False
    driver._download_domain_error = None
    driver._use_managed_origin = base_url is None
    driver._managed_origin = None
    driver.auth = SimpleNamespace(
        get_access_key=lambda: "fixture-access",
        private_download_url=lambda url, *, expires: (
            f"{url}?e={expires}&token={_FIXTURE_TOKEN}"
        ),
    )
    stored = {}
    events = []
    dns_queries = []
    downloads = []
    body_chunks = []
    blocked_addresses = {
        "blocked_address": (socket.AF_INET, ("127.0.0.1",)),
        "site_local_address": (socket.AF_INET6, ("fec0::1", 0, 0)),
        "ipv6_scope_id": (socket.AF_INET6, ("2606:4700:4700::1111", 0, 2)),
    }

    async def put(key, content, *, mime_type, visibility):
        assert mime_type == "text/plain"
        assert key.startswith(".novusai-test/")
        assert visibility == (
            StorageVisibility.PRIVATE if is_private else StorageVisibility.PUBLIC
        )
        await driver.get_url(key, visibility=visibility)
        stored[key] = content.read()
        assert stored[key].startswith(b"NovusAI storage connection test\n")
        assert len(stored[key].splitlines()[1]) == 32
        events.append("put")

    async def exists(key):
        events.append("present" if key in stored else "absent")
        return key in stored

    async def delete(key):
        events.append("delete")
        return stored.pop(key, None) is not None

    async def getaddrinfo(request_host, request_port, **_kwargs):
        dns_queries.append((request_host, request_port))
        family, (address, *ipv6_fields) = blocked_addresses.get(
            failure, (socket.AF_INET, (_PINNED_ADDRESS,))
        )
        return [
            (family, socket.SOCK_STREAM, 6, "", (address, request_port, *ipv6_fields))
        ]

    class OversizedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for name, chunk in (
                ("exact", next(iter(stored.values()))),
                ("overrun", b"!"),
                ("unread", b"extra content"),
            ):
                body_chunks.append(name)
                yield chunk

    def handle(request):
        if request.url.host == "uc.qiniuapi.com":
            assert driver._use_managed_origin
            return httpx.Response(
                200, json={"hosts": [{"io_src": {"domains": [_NATIVE_HOST]}}]}
            )
        downloads.append(request)
        events.append("download")
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == _PINNED_ADDRESS
        assert request.url.port == (8443 if base_url else None)
        assert request.extensions["sni_hostname"] == host
        assert request.headers["Host"] == (f"{host}:8443" if base_url else host)
        assert request.headers["Accept-Encoding"] == "identity"
        key = next(iter(stored))
        assert request.url.path == (
            f"/files/objects/{key}" if base_url else f"/objects/{key}"
        )
        assert dict(request.url.params) == (
            {"e": "300", "token": _FIXTURE_TOKEN} if is_private else {}
        )
        if failure == "missing":
            return httpx.Response(404, content=b"provider details")
        if failure == "redirect":
            return httpx.Response(
                302, headers={"Location": "https://another.example/fixture"}
            )
        if failure == "invalid_status":
            return httpx.Response(206, content=stored[key])
        if failure == "too_large":
            return httpx.Response(200, stream=OversizedStream())
        if failure == "compressed":
            return httpx.Response(
                200, headers={"Content-Encoding": "gzip"}, stream=OversizedStream()
            )
        return httpx.Response(
            200, content=b"wrong bytes" if failure == "wrong_bytes" else stored[key]
        )

    monkeypatch.setattr(driver, "put", put)
    monkeypatch.setattr(driver, "exists", exists)
    monkeypatch.setattr(driver, "delete", delete)
    monkeypatch.setattr(probes.storage_manager, "get_driver", lambda _config: driver)
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)

    transport = httpx.MockTransport(handle)
    async_client = httpx.AsyncClient

    def create_client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return async_client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", create_client)
    wire_logger = logging.getLogger("httpx")
    token = trace_id_var.set(_TRACE)
    wire_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="httpx"):
            result = await probes.StorageConnectionProbeService.test(
                driver="qiniu-kodo",
                root_path="fixture-bucket",
                base_url=base_url or "",
                options={"is_private": is_private},
            )
            wire_logger.warning("outside-Qiniu-visible")
    finally:
        trace_id_var.reset(token)
        wire_logger.removeHandler(caplog.handler)

    assert dns_queries == [(host, 8443 if base_url else 443)]
    assert len(downloads) == (0 if failure in blocked_addresses else 1)
    assert events[:2] == ["put", "present"]
    assert events[2:-2] == ([] if failure in blocked_addresses else ["download"])
    assert events[-2:] == ["delete", "absent"]
    assert stored == {}
    assert body_chunks == (["exact", "overrun"] if failure == "too_large" else [])
    assert "outside-Qiniu-visible" in caplog.text
    for sensitive in (_FIXTURE_TOKEN, _BOUND_HOST, _NATIVE_HOST, "fixture-access"):
        assert sensitive not in caplog.text

    if failure is None:
        assert result == {"success": True}
    else:
        assert result["success"] is False
        assert result["trace_id"] == _TRACE
        assert _("config.storage.qiniu_download_failed") in result["errors"][0]
        assert "provider details" not in result["errors"][0]


@pytest.mark.parametrize("locale", ["zh_CN", "en"])
@pytest.mark.parametrize(
    ("is_private", "visibility", "message_key"),
    [
        (False, StorageVisibility.PRIVATE, "qiniu_private_bucket_required"),
        (True, StorageVisibility.PUBLIC, "qiniu_public_bucket_required"),
    ],
)
async def test_qiniu_visibility_conflict_is_localized_and_explicit(
    locale, is_private, visibility, message_key
):
    driver_cls = _load_plugin_driver_module("qiniu-kodo").KodoStorageDriver
    driver = object.__new__(driver_cls)
    driver.is_private = is_private
    previous_locale = get_locale()
    set_locale(locale)
    try:
        key = f"config.storage.{message_key}"
        expected = _(key)
        assert expected != key
        with pytest.raises(StorageConfigError) as upload:
            await driver.put("probe.txt", None, visibility=visibility)
        with pytest.raises(StorageConfigError) as read:
            await driver.get_url("probe.txt", visibility=visibility)
        for failure in (upload, read):
            assert failure.value.status_code == 422
            assert failure.value.data == {"reason": "qiniu_visibility_conflict"}
            assert failure.value.message == expected
    finally:
        set_locale(previous_locale)
