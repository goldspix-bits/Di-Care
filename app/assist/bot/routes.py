"""HTTP routes for the photo bot and its phones."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.concurrency import run_in_threadpool

from app.assist.bot import service
from app.assist.bot.contracts import (
    BotBoard,
    BotReply,
    PhoneEndRequest,
    PhoneRequest,
    PhoneResult,
)
from app.assist.gateway import Reader, gateway
from app.assist.photos.routes import PICTURE
from app.assist.photos.service import Route
from app.finance.receipts.service import MAX_BYTES
from app.identity.access import Access
from app.identity.errors import error
from app.sessions.lifecycle import Refused
from app.sessions.routes import ERRORS, Caller, IdempotencyKey, TooLarge, read_body

COMMAND: dict[str, Any] = dict(
    response_model=PhoneResult,
    status_code=201,
    responses={200: {"model": PhoneResult, "description": "Earlier result"}},
)


def bot_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    route: Route = "off",
    instead: Reader | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/bot", tags=["bot"], responses=ERRORS)
    service_of = instead or gateway(route)

    # Authenticate again after the work, as the session routes do.

    @router.get("", operation_id="readBot", response_model=BotBoard)
    def board(request: Request, response: Response) -> BotBoard:
        subject, binding = reader(request)
        found = service.read_board(access, subject, binding, route)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post("/phones", operation_id="enrolPhone", **COMMAND)
    def enrol(
        request: Request, response: Response, body: PhoneRequest, key: IdempotencyKey
    ) -> PhoneResult:
        subject, binding = writer(request)
        found, created = service.enrol_phone(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if created else 200
        return found

    @router.post("/phones/{phone_id}/end", operation_id="endPhone", **COMMAND)
    def end(
        request: Request,
        response: Response,
        phone_id: UUID,
        body: PhoneEndRequest,
        key: IdempotencyKey,
    ) -> PhoneResult:
        subject, binding = writer(request)
        found, created = service.end_phone(
            access, subject, binding, key, phone_id, body
        )
        writer(request)
        response.status_code = 201 if created else 200
        return found

    @router.post(
        "/messages",
        operation_id="sendTestMessage",
        response_model=BotReply,
        openapi_extra=PICTURE,
    )
    async def message(
        request: Request,
        message_id: Annotated[str, Query(pattern=r"^[A-Za-z0-9._:=-]{1,200}$")],
        sent_at: Annotated[AwareDatetime, Query()],
        # A header, because addresses end up in logs.
        sender: Annotated[
            str, Header(alias="X-Bot-Sender", pattern=r"^\+[1-9][0-9]{7,14}$")
        ],
        group: Annotated[bool, Query()] = False,
    ) -> BotReply | JSONResponse:
        """The test phone. Without a stand-in there is no way in from here."""
        subject, binding = writer(request)
        if route != "stand_in":
            raise Refused(404, "not_found")
        try:
            content = await read_body(request, MAX_BYTES)
        except TooLarge:
            return error(413, "file_too_large")
        found = await run_in_threadpool(
            service.receive,
            access,
            subject,
            binding,
            service_of,
            message_id,
            sent_at,
            sender,
            group,
            content,
        )
        writer(request)
        return found

    return router
