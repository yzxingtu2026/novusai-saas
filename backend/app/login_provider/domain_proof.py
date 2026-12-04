"""Storage and host-scoped lookup for WeCom domain proof files."""

from __future__ import annotations

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.domains import normalize_configured_host, normalize_host_header
from app.core.i18n import _
from app.login_provider.domain_proof_validation import InvalidDomainProof
from app.login_provider.domain_proof_validation import (
    validate_proof_file as _validate_proof_file,
)
from app.middleware.tenant import get_tenant_context, is_platform_host

_TABLE = "px_wecom_admin_login_domain_proofs"


def validate_proof_file(filename: str, content_base64: str) -> bytes:
    try:
        return _validate_proof_file(filename, content_base64)
    except InvalidDomainProof as exc:
        message = (
            "wecom_login.domain_proof_filename_invalid"
            if exc.filename
            else "wecom_login.domain_proof_content_invalid"
        )
        raise HTTPException(400, _(message)) from None


async def list_domain_proofs(
    db: AsyncSession, side: str, tenant_id: int | None, domains: list[str]
) -> list[dict[str, str]]:
    if not domains:
        return []
    rows = await db.execute(
        text(
            f"SELECT host, filename FROM {_TABLE} "
            "WHERE side = :side AND tenant_id IS NOT DISTINCT FROM :tenant_id "
            "AND host = ANY(CAST(:domains AS text[])) ORDER BY host"
        ),
        {"side": side, "tenant_id": tenant_id, "domains": domains},
    )
    return [
        {
            "host": row.host,
            "filename": row.filename,
            "url": f"https://{row.host}/{row.filename}",
        }
        for row in rows
    ]


async def save_domain_proof(
    db: AsyncSession,
    side: str,
    tenant_id: int | None,
    host: str,
    filename: str,
    content: bytes,
) -> None:
    await db.execute(
        text(
            f"INSERT INTO {_TABLE} (side, tenant_id, host, filename, content) "
            "VALUES (:side, :tenant_id, :host, :filename, :content) "
            "ON CONFLICT (host) WHERE side = 'admin' "
            "DO UPDATE SET filename = EXCLUDED.filename, content = EXCLUDED.content, "
            "updated_at = now()"
            if side == "admin"
            else f"INSERT INTO {_TABLE} (side, tenant_id, host, filename, content) "
            "VALUES (:side, :tenant_id, :host, :filename, :content) "
            "ON CONFLICT (tenant_id, host) WHERE side = 'tenant' "
            "DO UPDATE SET filename = EXCLUDED.filename, content = EXCLUDED.content, "
            "updated_at = now()"
        ),
        {
            "side": side,
            "tenant_id": tenant_id,
            "host": host,
            "filename": filename,
            "content": content,
        },
    )


async def resolve_public_domain_proof(db: AsyncSession, request: Request):
    host = normalize_host_header(request.headers.get("host", ""))
    if not host:
        return None

    tenant_id: int | None = None
    if is_platform_host(host):
        side = "admin"
        if host not in {
            normalize_configured_host(item) for item in settings.platform_domains_list
        }:
            return None
    else:
        context = get_tenant_context(request)
        if not context or not context.is_resolved or context.tenant_id is None:
            return None
        side = "tenant"
        tenant_id = context.tenant_id
        from app.login_provider.runtime import (
            _verified_tenant_domain,
            _wecom_grant_stamp,
        )

        if await _wecom_grant_stamp(db, tenant_id, locked=False) is None:
            return None
        if await _verified_tenant_domain(db, tenant_id, host, locked=False) is None:
            return None

    if side == "admin":
        from app.login_provider.runtime import _wecom_grant_stamp

        if await _wecom_grant_stamp(db, None, locked=False) is None:
            return None

    return await _proof_row(db, side, tenant_id, host)


async def _proof_row(db: AsyncSession, side: str, tenant_id: int | None, host: str):
    result = await db.execute(
        text(
            f"SELECT filename, content FROM {_TABLE} "
            "WHERE side = :side AND tenant_id IS NOT DISTINCT FROM :tenant_id "
            "AND host = :host"
        ),
        {"side": side, "tenant_id": tenant_id, "host": host},
    )
    return result.mappings().one_or_none()
