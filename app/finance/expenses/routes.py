"""HTTP routes for expenses and their decisions. Exporting is a job, not a route."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.finance.expenses import service
from app.finance.expenses.contracts import (
    ExpenseDecisionRequest,
    ExpenseList,
    ExpenseRequest,
    ExpenseResult,
    ExpenseReversalRequest,
)
from app.finance.expenses.policy import ExpensePolicy
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

EARLIER: dict[int | str, dict[str, Any]] = {
    200: {"model": ExpenseResult, "description": "Earlier result"}
}


def expense_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    policy: ExpensePolicy | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["expenses"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(
        request: Request, response: Response, done: service.Changed
    ) -> ExpenseResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/expenses",
        operation_id="requestExpense",
        response_model=ExpenseResult,
        status_code=201,
        responses=EARLIER,
    )
    def ask(
        request: Request,
        response: Response,
        body: ExpenseRequest,
        key: IdempotencyKey,
    ) -> ExpenseResult:
        subject, binding = writer(request)
        done = service.request_expense(access, subject, binding, key, body, policy)
        return answer(request, response, done)

    @router.post(
        "/expenses/{expense_id}/reversals",
        operation_id="requestExpenseReversal",
        response_model=ExpenseResult,
        status_code=201,
        responses=EARLIER,
    )
    def undo(
        request: Request,
        response: Response,
        expense_id: UUID,
        body: ExpenseReversalRequest,
        key: IdempotencyKey,
    ) -> ExpenseResult:
        subject, binding = writer(request)
        done = service.request_reversal(access, subject, binding, key, expense_id, body)
        return answer(request, response, done)

    @router.post(
        "/expenses/{expense_id}/decision",
        operation_id="decideExpense",
        response_model=ExpenseResult,
        status_code=201,
        responses=EARLIER,
    )
    def decide(
        request: Request,
        response: Response,
        expense_id: UUID,
        body: ExpenseDecisionRequest,
        key: IdempotencyKey,
    ) -> ExpenseResult:
        subject, binding = writer(request)
        done = service.decide_expense(access, subject, binding, key, expense_id, body)
        return answer(request, response, done)

    @router.get(
        "/expenses",
        operation_id="listExpenses",
        response_model=ExpenseList,
    )
    def expenses(request: Request, response: Response) -> ExpenseList:
        subject, binding = reader(request)
        found = service.read_expenses(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
