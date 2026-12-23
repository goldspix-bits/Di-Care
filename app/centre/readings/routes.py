"""HTTP routes for readings and the release of a loop."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.centre.readings import service
from app.centre.readings.contracts import (
    LoopView,
    ReadingRequest,
    ReadingResult,
    ReleaseRequest,
    ReleaseResult,
)
from app.identity.access import Access
from app.sessions.routes import (
    ERRORS,
    Caller,
    IdempotencyKey,
    IfMatch,
    session_version,
)


def reading_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["readings"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/readings",
        operation_id="recordReading",
        response_model=ReadingResult,
        status_code=201,
        responses={200: {"model": ReadingResult, "description": "Earlier result"}},
    )
    def record(
        request: Request, response: Response, body: ReadingRequest, key: IdempotencyKey
    ) -> ReadingResult:
        subject, binding = writer(request)
        done = service.record_reading(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/loops/{loop_id}", operation_id="readLoop", response_model=LoopView)
    def loop(request: Request, response: Response, loop_id: UUID) -> LoopView:
        subject, binding = reader(request)
        view = service.read_loop(access, subject, binding, loop_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return view

    @router.post(
        "/loops/{loop_id}/release",
        operation_id="releaseLoop",
        response_model=ReleaseResult,
        status_code=201,
        responses={200: {"model": ReleaseResult, "description": "Earlier result"}},
    )
    def release(
        request: Request,
        response: Response,
        loop_id: UUID,
        body: ReleaseRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> ReleaseResult:
        subject, binding = writer(request)
        done = service.release_loop(
            access, subject, binding, key, loop_id, session_version(version), body
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    return router
