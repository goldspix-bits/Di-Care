"""HTTP routes for loop holds and writer contact. No route releases a loop."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.centre.writer import service
from app.centre.writer.contracts import (
    ContactRequest,
    ContactResult,
    HoldRequest,
    HoldResult,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def loop_router(access: Access, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["loops"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/loops/{loop_id}/holds",
        operation_id="recordHold",
        response_model=HoldResult,
        status_code=201,
        responses={200: {"model": HoldResult, "description": "Earlier result"}},
    )
    def hold(
        request: Request,
        response: Response,
        loop_id: UUID,
        body: HoldRequest,
        key: IdempotencyKey,
    ) -> HoldResult:
        subject, binding = writer(request)
        done = service.record_hold(access, subject, binding, key, loop_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/loops/{loop_id}/contact",
        operation_id="renewContact",
        response_model=ContactResult,
    )
    def contact(
        request: Request, response: Response, loop_id: UUID, body: ContactRequest
    ) -> ContactResult:
        subject, binding = writer(request)
        result = service.renew_contact(access, subject, binding, loop_id, body)
        writer(request)
        response.headers["cache-control"] = "no-store"
        return result

    return router
