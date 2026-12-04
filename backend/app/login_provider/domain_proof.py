"""Storage and host-scoped lookup for WeCom domain proof files."""

from __future__ import annotations

from fastapi import Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.login_provider.domain_proof_validation import valid_proof_filename
from app.login_provider.runtime import resolve_domain_proof_provider

_TABLE = "px_wecom_admin_login_domain_proofs"
_PUBLIC_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


def _metadata(host: str, filename: str) -> dict[str, str]:
    return {"host": host, "filename": filename, "url": f"https://{host}/{filename}"}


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
    return [_metadata(row.host, row.filename) for row in rows]


async def save_domain_proof(
    db: AsyncSession,
    side: str,
    tenant_id: int | None,
    host: str,
    filename: str,
    content: bytes,
) -> dict[str, str]:
    await db.execute(
        text(
            f"INSERT INTO {_TABLE} (side, tenant_id, host, filename, content) "
            "VALUES (:side, :tenant_id, :host, :filename, :content) "
            "ON CONFLICT (host) DO UPDATE SET side = EXCLUDED.side, "
            "tenant_id = EXCLUDED.tenant_id, filename = EXCLUDED.filename, "
            "content = EXCLUDED.content, "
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
    return _metadata(host, filename)


async def serve_domain_proof(
    db: AsyncSession, request: Request, filename: str
) -> Response:
    if not valid_proof_filename(filename):
        return Response(status_code=404, headers=_PUBLIC_HEADERS)
    bundle = await resolve_domain_proof_provider(db, request)
    if bundle is None:
        return Response(status_code=404, headers=_PUBLIC_HEADERS)
    result = await db.execute(
        text(
            f"SELECT content FROM {_TABLE} "
            "WHERE host = :host AND side = :side "
            "AND tenant_id IS NOT DISTINCT FROM :tenant_id AND filename = :filename"
        ),
        {
            "side": bundle.side,
            "tenant_id": bundle.tenant_id,
            "host": bundle.host,
            "filename": filename,
        },
    )
    content = result.scalar_one_or_none()
    if content is None:
        return Response(status_code=404, headers=_PUBLIC_HEADERS)
    if request.method == "HEAD":
        return Response(
            media_type="text/plain",
            headers={**_PUBLIC_HEADERS, "Content-Length": str(len(content))},
        )
    return Response(content, media_type="text/plain", headers=_PUBLIC_HEADERS)
