"""HTTP routes for roster commits, sessions and station readiness."""

import re
from collections.abc import Callable, Container, Mapping
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from app.centre.guard.service import Readiness, stations
from app.events.service import CommandDenied, read_receipt
from app.identity.access import Access, Binding
from app.identity.errors import error
from app.roster.preview import MAX_BYTES, PreviewError
from app.sessions import service
from app.sessions.contracts import (
    CommandReceipt,
    CommitResult,
    FinishRequest,
    RosterPage,
    SessionResult,
    SessionView,
    StartRequest,
    StationList,
    StationView,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused

# Returns the verified subject and selected binding, or raises.
Caller = Callable[[Request], tuple[str, Binding]]

IdempotencyKey = Annotated[
    UUID,
    Header(
        alias="Idempotency-Key",
        description="New for each intended change. Reuse it to retry the same request.",
    ),
]
IfMatch = Annotated[
    str,
    Header(
        alias="If-Match",
        pattern=r'^"?[1-9][0-9]{0,18}"?$',
        description="The session version last read.",
    ),
]

ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"$ref": f"#/components/responses/Error{status}"}
    for status in (401, 403, 404, 409, 422, 503)
}
_CSV_BODY = {
    "requestBody": {
        "required": True,
        "content": {"text/csv": {"schema": {"type": "string"}}},
    }
}


class TooLarge(Exception):
    pass


async def read_body(request: Request, most: int = MAX_BYTES) -> bytes:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > most:
            raise TooLarge
        content.extend(chunk)
    return bytes(content)


def is_csv(request: Request) -> bool:
    media_type = request.headers.get("content-type", "").partition(";")[0]
    return media_type.strip().lower() == "text/csv"


def session_version(value: str) -> int:
    version = int(re.sub('"', "", value))
    if version >= 2**63:
        raise Refused(422, "invalid_request", ("If-Match",))
    return version


async def refused(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Refused)
    return error(exc.status, exc.code, exc.retry, exc.fields)


def session_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    stock: service.StockPort | None = None,
    blocks: Callable[[Connection], Mapping[UUID, Readiness]] | None = None,
    faulty: Callable[[Connection], Container[UUID]] | None = None,
    ends: Callable[[Connection], Mapping[UUID, datetime]] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["sessions"], responses=ERRORS)
    port = service.UnscannedStock() if stock is None else stock

    # Authenticate again after the work. A logout or switch meanwhile must not
    # disclose the result.

    @router.post(
        "/rosters/commit",
        operation_id="commitRoster",
        response_model=CommitResult,
        status_code=201,
        openapi_extra=_CSV_BODY,
        responses={200: {"model": CommitResult, "description": "Earlier result"}},
    )
    async def commit(
        request: Request,
        response: Response,
        key: IdempotencyKey,
        checksum: Annotated[str, Header(alias="X-Roster-SHA256")],
        source_date: Annotated[date, Query()],
        occurred_at: Annotated[AwareDatetime, Query()],
    ) -> CommitResult | JSONResponse:
        subject, binding = writer(request)
        if not is_csv(request):
            return error(415, "invalid_content_type")
        try:
            content = await read_body(request)
            done = await run_in_threadpool(
                service.commit_roster,
                access,
                subject,
                binding,
                key,
                content,
                checksum,
                source_date,
                occurred_at,
            )
        except TooLarge:
            return error(413, "file_too_large")
        except PreviewError as exc:
            writer(request)
            return error(422, str(exc))
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/rosters", operation_id="readRoster", response_model=RosterPage)
    def roster(
        request: Request,
        service_date: date,
        shift_code: str | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE)] = 100,
    ) -> RosterPage:
        subject, binding = reader(request)
        page = service.read_roster(
            access, subject, binding, service_date, shift_code, cursor, limit
        )
        reader(request)
        return page

    @router.get(
        "/sessions/{session_id}",
        operation_id="readSession",
        response_model=SessionView,
    )
    def session(request: Request, session_id: UUID) -> SessionView:
        subject, binding = reader(request)
        view = service.read_session(access, subject, binding, session_id)
        reader(request)
        return view

    @router.post(
        "/sessions/{session_id}/start",
        operation_id="startSession",
        response_model=SessionResult,
        status_code=201,
        responses={200: {"model": SessionResult, "description": "Earlier result"}},
    )
    def start(
        request: Request,
        response: Response,
        session_id: UUID,
        body: StartRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> SessionResult:
        subject, binding = writer(request)
        done = service.start_session(
            access, subject, binding, key, session_id, session_version(version), body
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/sessions/{session_id}/finish",
        operation_id="finishSession",
        response_model=SessionResult,
        status_code=201,
        responses={200: {"model": SessionResult, "description": "Earlier result"}},
    )
    def finish(
        request: Request,
        response: Response,
        session_id: UUID,
        body: FinishRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> SessionResult:
        subject, binding = writer(request)
        done = service.finish_session(
            access,
            subject,
            binding,
            key,
            session_id,
            session_version(version),
            body,
            port,
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/bookings/{booking_id}/outcome",
        operation_id="recordUndelivered",
        response_model=SessionResult,
        status_code=201,
        responses={200: {"model": SessionResult, "description": "Earlier result"}},
    )
    def outcome(
        request: Request,
        response: Response,
        booking_id: UUID,
        body: UndeliveredRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> SessionResult:
        subject, binding = writer(request)
        done = service.record_undelivered(
            access,
            subject,
            binding,
            key,
            booking_id,
            session_version(version),
            body,
            port,
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/stations", operation_id="readStations", response_model=StationList)
    def station_list(request: Request) -> StationList:
        subject, binding = reader(request)
        found = stations(access, subject, binding, blocks, faulty, ends)
        day = service.centre_day(access, subject, binding)
        reader(request)
        return StationList(
            stations=tuple(
                StationView(
                    station_id=item.station_id,
                    loop_id=item.loop_id,
                    loop_version=item.loop_version,
                    readiness=item.readiness,
                    out_of_service=item.out_of_service,
                    ready_for_seconds=item.ready_for_seconds,
                )
                for item in found
            ),
            service_date=day,
        )

    @router.get(
        "/receipts/{key}", operation_id="readReceipt", response_model=CommandReceipt
    )
    def receipt(request: Request, key: UUID) -> CommandReceipt:
        """Find out whether a command was saved after its response was lost."""
        subject, binding = reader(request)
        try:
            found = read_receipt(access, subject, binding, key)
        except CommandDenied as exc:
            raise Refused(404, "not_found") from exc
        reader(request)
        return CommandReceipt(event_id=found.event_id, accepted_at=found.accepted_at)

    return router
