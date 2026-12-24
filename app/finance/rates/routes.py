"""HTTP routes for rates, their changes and decisions."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.finance.comparison.terms import BillingTerm
from app.finance.rates import service
from app.finance.rates.contracts import (
    RateBoard,
    RateDecisionRequest,
    RateEndRequest,
    RatePrice,
    RateRequest,
    RateResult,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

COMMAND: dict[str, Any] = dict(
    response_model=RateResult,
    status_code=201,
    responses={200: {"model": RateResult, "description": "Earlier result"}},
)


def rate_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    terms: tuple[BillingTerm, ...] = (),
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/rates", tags=["rates"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(
        request: Request, response: Response, done: service.Changed
    ) -> RateResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("", operation_id="readRates", response_model=RateBoard)
    def rates(request: Request, response: Response) -> RateBoard:
        subject, binding = reader(request)
        found = service.read_rates(access, subject, binding, terms)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post("", operation_id="requestRate", **COMMAND)
    def add(
        request: Request, response: Response, body: RateRequest, key: IdempotencyKey
    ) -> RateResult:
        subject, binding = writer(request)
        done = service.request_rate(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post("/{rate_id}/price", operation_id="requestNewPrice", **COMMAND)
    def price(
        request: Request,
        response: Response,
        rate_id: UUID,
        body: RatePrice,
        key: IdempotencyKey,
    ) -> RateResult:
        subject, binding = writer(request)
        done = service.request_change(access, subject, binding, key, rate_id, body)
        return answer(request, response, done)

    @router.post("/{rate_id}/end", operation_id="requestRateEnd", **COMMAND)
    def end(
        request: Request,
        response: Response,
        rate_id: UUID,
        body: RateEndRequest,
        key: IdempotencyKey,
    ) -> RateResult:
        subject, binding = writer(request)
        done = service.request_change(access, subject, binding, key, rate_id, body)
        return answer(request, response, done)

    @router.post("/{change_id}/decision", operation_id="decideRate", **COMMAND)
    def decide(
        request: Request,
        response: Response,
        change_id: UUID,
        body: RateDecisionRequest,
        key: IdempotencyKey,
    ) -> RateResult:
        subject, binding = writer(request)
        done = service.decide_rate(access, subject, binding, key, change_id, body)
        return answer(request, response, done)

    return router
