"""HTTP routes for uses that already happened and their open disputes."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.conflicts import service
from app.stock.conflicts.contracts import ClaimResult, DisputeList
from app.stock.issue.contracts import UseRequest


def conflict_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["conflicts"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/sessions/{session_id}/claims",
        operation_id="submitUseClaim",
        response_model=ClaimResult,
        status_code=201,
        responses={200: {"model": ClaimResult, "description": "Earlier result"}},
    )
    def claim(
        request: Request,
        response: Response,
        session_id: UUID,
        body: UseRequest,
        key: IdempotencyKey,
    ) -> ClaimResult:
        subject, binding = writer(request)
        done = service.submit_claim(access, subject, binding, key, session_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/disputes", operation_id="readDisputes", response_model=DisputeList)
    def disputes(request: Request) -> DisputeList:
        subject, binding = reader(request)
        found = service.read_disputes(access, subject, binding)
        reader(request)
        return found

    return router
