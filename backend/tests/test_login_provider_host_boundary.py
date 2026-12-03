"""中文: 验证企微入口的域名和日志边界。 EN: Cover the WeCom host and logging boundaries."""

import logging

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core.logging import _format_log_message
from app.login_provider.runtime import request_login_scope
from app.middleware.tenant import TenantContext


def _request(host, *, scheme="https", method="GET", tenant=None):
    return Request(
        {
            "type": "http",
            "scheme": scheme,
            "method": method,
            "path": "/api/public/login-provider/tenant",
            "headers": [
                (b"host", host.encode()),
                (b"origin", b"https://alpha.example.test"),
            ],
            "state": {"tenant_ctx": tenant},
        }
    )


def test_verified_tenant_lookup_uses_the_actual_https_authority(monkeypatch):
    monkeypatch.setattr(
        "app.login_provider.runtime.is_platform_host",
        lambda host: host == "platform.example.test",
    )
    tenant = TenantContext(
        tenant_id=731,
        tenant=object(),
        domain_type="subdomain",
        origin_host="alpha.example.test",
    )
    assert request_login_scope(
        _request("alpha.example.test:443", tenant=tenant), "tenant"
    ) == (
        731,
        "alpha.example.test",
    )
    assert request_login_scope(_request("platform.example.test"), "admin") == (
        None,
        "platform.example.test",
    )
    for host, scheme in (
        ("platform.example.test", "https"),
        ("alpha.example.test:8443", "https"),
        ("alpha.example.test", "http"),
        ("alpha.example.test@foreign.test", "https"),
    ):
        with pytest.raises(HTTPException) as exc:
            request_login_scope(_request(host, scheme=scheme, tenant=tenant), "tenant")
        assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        request_login_scope(
            _request("beta.example.test", method="POST", tenant=tenant), "tenant"
        )
    assert exc.value.status_code == 403


@pytest.mark.parametrize("side", ["admin", "tenant"])
def test_callback_access_log_retains_endpoint_but_omits_provider_query(side):
    path = f"/api/public/login-provider/{side}/callback"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1",
            "GET",
            f"{path}?code=fixture-code&state=fixture-state",
            "1.1",
            303,
        ),
        None,
    )
    assert _format_log_message(record) == f'127.0.0.1 - "GET {path} HTTP/1.1" 303'
    record.args = ("127.0.0.1", "GET", "/tenant/operation-logs?page=2", "1.1", 200)
    assert _format_log_message(record) == record.getMessage()
