"""HTTP routes for texts about weekly reports."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.assist.briefing import service
from app.assist.briefing.contracts import (
    BriefingDecisionRequest,
    BriefingRequest,
    BriefingResult,
    BriefingView,
)
from app.assist.gateway import Reader, gateway
from app.assist.photos.service import Route
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

COMMAND: dict[str, Any] = dict(
    response_model=BriefingResult,
    status_code=201,
    responses={200: {"model": BriefingResult, "description": "Earlier result"}},
)


def briefing_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    route: Route = "off",
    instead: Reader | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["briefings"], responses=ERRORS)
    service_of = instead or gateway(route)

    # Authenticate again after the work, as the session routes do.

    def answer(
        request: Request, response: Response, done: service.Done
    ) -> BriefingResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/digests/{digest_id}/briefing",
        operation_id="readBriefing",
        response_model=BriefingView,
    )
    def read(request: Request, response: Response, digest_id: UUID) -> BriefingView:
        subject, binding = reader(request)
        found = service.read_briefing(access, subject, binding, digest_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post(
        "/digests/{digest_id}/briefing", operation_id="draftBriefing", **COMMAND
    )
    def draft(
        request: Request,
        response: Response,
        digest_id: UUID,
        body: BriefingRequest,
        key: IdempotencyKey,
    ) -> BriefingResult:
        subject, binding = writer(request)
        done = service.draft_briefing(
            access, subject, binding, service_of, key, digest_id, body
        )
        return answer(request, response, done)

    @router.post(
        "/briefings/{briefing_id}/decision", operation_id="decideBriefing", **COMMAND
    )
    def decide(
        request: Request,
        response: Response,
        briefing_id: UUID,
        body: BriefingDecisionRequest,
        key: IdempotencyKey,
    ) -> BriefingResult:
        subject, binding = writer(request)
        done = service.decide_briefing(access, subject, binding, key, briefing_id, body)
        return answer(request, response, done)

    return router
