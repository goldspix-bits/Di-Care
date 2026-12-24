"""HTTP routes for patients who come without a booking."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.roster.walkins import service
from app.roster.walkins.contracts import (
    MatchDecision,
    MatchResult,
    WalkInRequest,
    WalkInResult,
    WalkIns,
)
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def _saved(model: type) -> dict[str, Any]:
    return dict(
        response_model=model,
        status_code=201,
        responses={200: {"model": model, "description": "Earlier result"}},
    )


def walk_ins_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/walk-ins", tags=["walk-ins"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.get("", operation_id="readWalkIns", response_model=WalkIns)
    def listed(request: Request) -> WalkIns:
        subject, binding = reader(request)
        found = service.read_walk_ins(access, subject, binding)
        reader(request)
        return found

    @router.post("", operation_id="addWalkIn", **_saved(WalkInResult))
    def add(
        request: Request, response: Response, body: WalkInRequest, key: IdempotencyKey
    ) -> WalkInResult:
        subject, binding = writer(request)
        result, created = service.add_walk_in(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if created else 200
        return result

    @router.post(
        "/bookings/{booking_id}", operation_id="decideMatch", **_saved(MatchResult)
    )
    def decide(
        request: Request,
        response: Response,
        booking_id: UUID,
        body: MatchDecision,
        key: IdempotencyKey,
    ) -> MatchResult:
        subject, binding = writer(request)
        result, created = service.decide_match(
            access, subject, binding, key, booking_id, body
        )
        writer(request)
        response.status_code = 201 if created else 200
        return result

    return router
