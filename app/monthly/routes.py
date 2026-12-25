"""HTTP routes for the totals of a month."""

from datetime import date

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.monthly import service
from app.monthly.contracts import MonthList, MonthRequest, MonthResult
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def monthly_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["monthly"], responses=ERRORS)

    @router.get(
        "/monthly-totals", operation_id="readMonthlyTotals", response_model=MonthList
    )
    def listed(request: Request, response: Response) -> MonthList:
        subject, binding = reader(request)
        found = service.read_months(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post(
        "/monthly-totals/{month}",
        operation_id="recordMonthlyTotals",
        response_model=MonthResult,
        status_code=201,
        responses={200: {"model": MonthResult, "description": "Earlier result"}},
    )
    def record(
        request: Request,
        response: Response,
        month: date,
        body: MonthRequest,
        key: IdempotencyKey,
    ) -> MonthResult:
        subject, binding = writer(request)
        done = service.record_month(access, subject, binding, key, month, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    return router
