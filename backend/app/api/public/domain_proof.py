"""Serve the active WeCom verification file from the site root."""

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import Response

from app.core.deps import DbSession
from app.login_provider.domain_proof import resolve_public_domain_proof
from app.login_provider.domain_proof_validation import valid_proof_filename
from app.rbac.decorators import public

router = APIRouter(tags=["企业微信域名校验"])


@router.api_route("/{filename}", methods=["GET", "HEAD"])
@public
async def domain_proof(filename: str, request: Request, db: DbSession):
    if not valid_proof_filename(filename):
        raise HTTPException(404)
    proof = await resolve_public_domain_proof(db, request)
    if proof is None or proof["filename"] != filename:
        raise HTTPException(404)
    return Response(
        content=proof["content"],
        media_type="text/plain",
        headers={
            "Cache-Control": "no-store, no-cache, max-age=0, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
