"""HTTP routes for stock counts and variance cases."""

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.counts import service
from app.stock.counts.contracts import CasePage, CountRequest, CountResult, CountView
from app.stock.counts.rules import CentreVariance


def count_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    policies: Sequence[CentreVariance] = (),
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["counts"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/counts",
        operation_id="recordCount",
        response_model=CountResult,
        status_code=201,
        responses={200: {"model": CountResult, "description": "Earlier result"}},
    )
    def record(
        request: Request, response: Response, body: CountRequest, key: IdempotencyKey
    ) -> CountResult:
        subject, binding = writer(request)
        here = (
            binding.scope.operator_id,
            binding.scope.site_id,
            binding.scope.entity_id,
        )
        policy = next(
            (p for p in policies if (p.operator_id, p.site_id, p.entity_id) == here),
            None,
        )
        done = service.record_count(access, subject, binding, key, body, policy)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/counts/{count_id}", operation_id="readCount", response_model=CountView
    )
    def count(request: Request, count_id: UUID) -> CountView:
        subject, binding = reader(request)
        view = service.read_count(access, subject, binding, count_id)
        reader(request)
        return view

    @router.get(
        "/variance-cases", operation_id="readVarianceCases", response_model=CasePage
    )
    def cases(
        request: Request,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE)] = 100,
    ) -> CasePage:
        subject, binding = reader(request)
        page = service.read_cases(access, subject, binding, cursor, limit)
        reader(request)
        return page

    return router
