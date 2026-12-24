"""HTTP routes for treatments that were written on paper."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.downtime import service
from app.sessions.downtime.contracts import (
    PaperList,
    PaperRequest,
    PaperResult,
    ReviewRequest,
    ReviewResult,
)
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def _saved(model: type) -> dict[str, Any]:
    return dict(
        response_model=model,
        status_code=201,
        responses={200: {"model": model, "description": "Earlier result"}},
    )


def downtime_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/downtime", tags=["downtime"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.get("", operation_id="readPaperEntries", response_model=PaperList)
    def listed(request: Request) -> PaperList:
        subject, binding = reader(request)
        found = service.list_paper(access, subject, binding)
        reader(request)
        return found

    @router.post("/{session_id}", operation_id="enterFromPaper", **_saved(PaperResult))
    def enter(
        request: Request,
        response: Response,
        session_id: UUID,
        body: PaperRequest,
        key: IdempotencyKey,
    ) -> PaperResult:
        subject, binding = writer(request)
        result, created = service.enter_paper(
            access, subject, binding, key, session_id, body
        )
        writer(request)
        response.status_code = 201 if created else 200
        return result

    @router.post(
        "/{session_id}/review", operation_id="reviewPaperEntry", **_saved(ReviewResult)
    )
    def review(
        request: Request,
        response: Response,
        session_id: UUID,
        body: ReviewRequest,
        key: IdempotencyKey,
    ) -> ReviewResult:
        subject, binding = writer(request)
        result, created = service.review_paper(
            access, subject, binding, key, session_id, body
        )
        writer(request)
        response.status_code = 201 if created else 200
        return result

    return router
