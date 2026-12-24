"""HTTP routes for the signed count of a centre's first stock."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.opening import service
from app.stock.opening.contracts import (
    OpeningCountRequest,
    OpeningCounts,
    OpeningPost,
    OpeningResult,
    OpeningSignature,
)

SAVED: dict[str, Any] = dict(
    response_model=OpeningResult,
    status_code=201,
    responses={200: {"model": OpeningResult, "description": "Earlier result"}},
)


def opening_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/opening-counts", tags=["opening"], responses=ERRORS
    )

    # Authenticate again after the work, as the session routes do.

    def answer(request: Request, response: Response, done: service.Done) -> Any:
        writer(request)
        response.status_code = 201 if done[1] else 200
        return done[0]

    @router.get("", operation_id="readOpeningCounts", response_model=OpeningCounts)
    def counts(request: Request) -> OpeningCounts:
        subject, binding = reader(request)
        found = service.read_counts(access, subject, binding)
        reader(request)
        return found

    @router.post("", operation_id="recordOpeningCount", **SAVED)
    def record(
        request: Request,
        response: Response,
        body: OpeningCountRequest,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.record_count(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post("/{count_id}/signature", operation_id="signOpeningCount", **SAVED)
    def sign(
        request: Request,
        response: Response,
        count_id: UUID,
        body: OpeningSignature,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.sign_count(access, subject, binding, key, count_id, body)
        return answer(request, response, done)

    @router.post("/{count_id}/posting", operation_id="postOpeningCount", **SAVED)
    def post(
        request: Request,
        response: Response,
        count_id: UUID,
        body: OpeningPost,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.post_count(access, subject, binding, key, count_id, body)
        return answer(request, response, done)

    return router
