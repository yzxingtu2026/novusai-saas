"""Minimal public discovery and fixed same-origin login callback."""

from fastapi import APIRouter, Request, Response

from app.core.deps import DbSession
from app.core.response import success
from app.login_provider.flows import (
    clear_exchange_cookie,
    consume_ticket,
    finish_callback,
    start_flow,
)
from app.login_provider.runtime import resolve_login_provider
from app.rbac.decorators import public

router = APIRouter(prefix="/login-provider", tags=["登录提供方"])


@router.get("/{side}")
@public
async def availability(side: str, request: Request, db: DbSession):
    bundle = await resolve_login_provider(db, request, side)
    available = False
    if bundle:
        available = bool(
            await bundle.provider.available_config(
                db, side, bundle.tenant_id, bundle.host
            )
        )
    return success(data={"available": available})


@router.post("/{side}/start")
@public
async def start_login(
    side: str,
    request: Request,
    response: Response,
    db: DbSession,
):
    data = await start_flow(db, request, response, side)
    return data if isinstance(data, Response) else success(data=data)


@router.get("/{side}/callback")
@public
async def callback(side: str, request: Request, db: DbSession):
    return await finish_callback(db, request, side)


@router.post("/{side}/exchange")
@public
async def exchange(side: str, request: Request, response: Response, db: DbSession):
    result = await consume_ticket(db, request, side, action="login")
    if isinstance(result, Response):
        return result
    await db.commit()
    clear_exchange_cookie(response, side)
    return success(data=result)
