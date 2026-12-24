"""HTTP routes for invoice observations and billing reviews."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.finance.comparison import service
from app.finance.comparison.contracts import (
    CompareRequest,
    CompareResult,
    ImportResult,
    InvoiceImport,
    ReviewDetail,
    ReviewPage,
    ReviewState,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def comparison_router(
    access: Access, reader: Caller, writer: Caller, terms: service.Terms = ()
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/billing", tags=["billing"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/invoices",
        operation_id="importInvoices",
        response_model=ImportResult,
        status_code=201,
        responses={200: {"model": ImportResult, "description": "Earlier result"}},
    )
    def invoices(
        request: Request, response: Response, body: InvoiceImport, key: IdempotencyKey
    ) -> ImportResult:
        subject, binding = writer(request)
        done = service.import_invoices(access, subject, binding, key, body, terms)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/comparisons",
        operation_id="compareDay",
        response_model=CompareResult,
        status_code=201,
        responses={200: {"model": CompareResult, "description": "Earlier result"}},
    )
    def comparisons(
        request: Request, response: Response, body: CompareRequest, key: IdempotencyKey
    ) -> CompareResult:
        subject, binding = writer(request)
        done = service.compare_day(access, subject, binding, key, body, terms)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/reviews", operation_id="readBillingReviews", response_model=ReviewPage
    )
    def reviews(
        request: Request,
        state: ReviewState | None = None,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE)] = 100,
    ) -> ReviewPage:
        subject, binding = reader(request)
        page = service.read_reviews(access, subject, binding, state, cursor, limit)
        reader(request)
        return page

    @router.get(
        "/reviews/{session_id}",
        operation_id="readBillingReview",
        response_model=ReviewDetail,
    )
    def review(request: Request, session_id: UUID) -> ReviewDetail:
        subject, binding = reader(request)
        detail = service.read_review(access, subject, binding, session_id)
        reader(request)
        return detail

    return router
