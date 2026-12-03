"""Minimal public discovery and fixed same-origin login callback."""

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.core.deps import DbSession
from app.core.response import success
from app.login_provider.flows import consume_ticket, finish_callback, start_flow
from app.login_provider.runtime import resolve_login_provider
from app.rbac.decorators import public

router = APIRouter(prefix="/login-provider", tags=["登录提供方"])


class TicketRequest(BaseModel):
    ticket: str


class StartRequest(BaseModel):
    router_mode: str = "hash"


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
    body: StartRequest,
):
    data = await start_flow(db, request, response, side, router_mode=body.router_mode)
    return data if isinstance(data, Response) else success(data=data)


@router.get("/{side}/callback")
@public
async def callback(
    side: str, request: Request, db: DbSession, code: str = "", state: str = ""
):
    return await finish_callback(db, request, side, code, state)


@router.post("/{side}/exchange")
@public
async def exchange(side: str, request: Request, db: DbSession, body: TicketRequest):
    result = await consume_ticket(db, request, side, body.ticket, action="login")
    if isinstance(result, Response):
        return result
    await db.commit()
    return success(data=result)
