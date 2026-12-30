"""HTTP routes for stock adjustments and their decisions."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.decisions import service
from app.stock.decisions.contracts import (
    AdjustmentList,
    AdjustmentRequest,
    AdjustmentResult,
    DecisionRequest,
    ReversalRequest,
)

EARLIER: dict[int | str, dict[str, Any]] = {
    200: {"model": AdjustmentResult, "description": "Earlier result"}
}


def decision_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["decisions"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(
        request: Request, response: Response, done: service.Changed
    ) -> AdjustmentResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/variance-cases/{case_id}/adjustments",
        operation_id="requestAdjustment",
        response_model=AdjustmentResult,
        status_code=201,
        responses=EARLIER,
    )
    def ask(
        request: Request,
        response: Response,
        case_id: UUID,
        body: AdjustmentRequest,
        key: IdempotencyKey,
    ) -> AdjustmentResult:
        subject, binding = writer(request)
        done = service.request_adjustment(access, subject, binding, key, case_id, body)
        return answer(request, response, done)

    @router.post(
        "/stock-adjustments/{adjustment_id}/reversals",
        operation_id="requestReversal",
        response_model=AdjustmentResult,
        status_code=201,
        responses=EARLIER,
    )
    def undo(
        request: Request,
        response: Response,
        adjustment_id: UUID,
        body: ReversalRequest,
        key: IdempotencyKey,
    ) -> AdjustmentResult:
        subject, binding = writer(request)
        done = service.request_reversal(
            access, subject, binding, key, adjustment_id, body
        )
        return answer(request, response, done)

    @router.post(
        "/stock-adjustments/{adjustment_id}/decision",
        operation_id="decideAdjustment",
        response_model=AdjustmentResult,
        status_code=201,
        responses=EARLIER,
    )
    def decide(
        request: Request,
        response: Response,
        adjustment_id: UUID,
        body: DecisionRequest,
        key: IdempotencyKey,
    ) -> AdjustmentResult:
        subject, binding = writer(request)
        done = service.decide_adjustment(
            access, subject, binding, key, adjustment_id, body
        )
        return answer(request, response, done)

    @router.get(
        "/stock-adjustments",
        operation_id="listAdjustments",
        response_model=AdjustmentList,
    )
    def adjustments(
        request: Request, response: Response, case_id: UUID | None = None
    ) -> AdjustmentList:
        subject, binding = reader(request)
        found = service.read_adjustments(access, subject, binding, case_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/stock-adjustments/reversible",
        operation_id="listReversible",
        response_model=AdjustmentList,
    )
    def reversible(request: Request, response: Response) -> AdjustmentList:
        subject, binding = reader(request)
        found = service.read_adjustments(access, subject, binding, reversible=True)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
