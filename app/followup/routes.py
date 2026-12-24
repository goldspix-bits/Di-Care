"""HTTP routes for incidents and follow-ups."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.followup import service
from app.followup.contracts import (
    BookingHistory,
    FollowUpList,
    FollowUpResult,
    Incident,
    IncidentRequest,
    IncidentResult,
    PlanRequest,
    ResolveRequest,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def followup_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["follow-ups"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/incidents",
        operation_id="openIncident",
        response_model=IncidentResult,
        status_code=201,
        responses={200: {"model": IncidentResult, "description": "Earlier result"}},
    )
    def opened(
        request: Request, response: Response, body: IncidentRequest, key: IdempotencyKey
    ) -> IncidentResult:
        subject, binding = writer(request)
        done = service.open_incident(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/incidents/{incident_id}",
        operation_id="readIncident",
        response_model=Incident,
    )
    def incident(request: Request, response: Response, incident_id: UUID) -> Incident:
        subject, binding = reader(request)
        found = service.read_incident(access, subject, binding, incident_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/follow-ups", operation_id="listFollowUps", response_model=FollowUpList
    )
    def follow_ups(request: Request, response: Response) -> FollowUpList:
        subject, binding = reader(request)
        found = service.read_follow_ups(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/sessions/{session_id}/bookings",
        operation_id="readBookingHistory",
        response_model=BookingHistory,
    )
    def history(
        request: Request, response: Response, session_id: UUID
    ) -> BookingHistory:
        subject, binding = reader(request)
        found = service.read_history(access, subject, binding, session_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    def answer(
        request: Request, response: Response, done: service.Stepped
    ) -> FollowUpResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/follow-ups/{follow_up_id}/plan",
        operation_id="planFollowUp",
        response_model=FollowUpResult,
        status_code=201,
        responses={200: {"model": FollowUpResult, "description": "Earlier result"}},
    )
    def plan(
        request: Request,
        response: Response,
        follow_up_id: UUID,
        body: PlanRequest,
        key: IdempotencyKey,
    ) -> FollowUpResult:
        subject, binding = writer(request)
        done = service.plan_follow_up(access, subject, binding, key, follow_up_id, body)
        return answer(request, response, done)

    @router.post(
        "/follow-ups/{follow_up_id}/resolve",
        operation_id="resolveFollowUp",
        response_model=FollowUpResult,
        status_code=201,
        responses={200: {"model": FollowUpResult, "description": "Earlier result"}},
    )
    def resolve(
        request: Request,
        response: Response,
        follow_up_id: UUID,
        body: ResolveRequest,
        key: IdempotencyKey,
    ) -> FollowUpResult:
        subject, binding = writer(request)
        done = service.resolve_follow_up(
            access, subject, binding, key, follow_up_id, body
        )
        return answer(request, response, done)

    return router
