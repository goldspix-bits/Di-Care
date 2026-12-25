"""HTTP routes for people and their access."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.people import service
from app.people.contracts import (
    AccessDecision,
    AccessEnd,
    AccessRequest,
    AccessResult,
    HeadOfficeRequest,
    People,
)
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

EARLIER: dict[int | str, dict[str, Any]] = {
    200: {"model": AccessResult, "description": "Earlier result"}
}


def people_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["people"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(
        request: Request, response: Response, done: service.Done
    ) -> AccessResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/people", operation_id="readPeople", response_model=People)
    def people(request: Request) -> People:
        subject, binding = reader(request)
        found = service.read_people(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/access-requests",
        operation_id="requestAccess",
        response_model=AccessResult,
        status_code=201,
        responses=EARLIER,
    )
    def ask(
        request: Request, response: Response, body: AccessRequest, key: IdempotencyKey
    ) -> AccessResult:
        subject, binding = writer(request)
        done = service.request_access(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post(
        "/head-office-requests",
        operation_id="requestHeadOffice",
        response_model=AccessResult,
        status_code=201,
        responses=EARLIER,
    )
    def ask_for_head_office(
        request: Request,
        response: Response,
        body: HeadOfficeRequest,
        key: IdempotencyKey,
    ) -> AccessResult:
        subject, binding = writer(request)
        done = service.request_access(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post(
        "/access-requests/{request_id}/decision",
        operation_id="decideAccess",
        response_model=AccessResult,
        status_code=201,
        responses=EARLIER,
    )
    def decide(
        request: Request,
        response: Response,
        request_id: UUID,
        body: AccessDecision,
        key: IdempotencyKey,
    ) -> AccessResult:
        subject, binding = writer(request)
        done = service.decide_access(access, subject, binding, key, request_id, body)
        return answer(request, response, done)

    @router.post(
        "/access-grants/{grant_id}/end",
        operation_id="endAccess",
        response_model=AccessResult,
        status_code=201,
        responses=EARLIER,
    )
    def end(
        request: Request,
        response: Response,
        grant_id: UUID,
        body: AccessEnd,
        key: IdempotencyKey,
    ) -> AccessResult:
        subject, binding = writer(request)
        done = service.end_access(access, subject, binding, key, grant_id, body)
        return answer(request, response, done)

    return router
