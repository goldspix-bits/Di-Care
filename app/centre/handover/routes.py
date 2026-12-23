"""HTTP routes for shift readiness and handover."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Request, Response

from app.centre.handover import service
from app.centre.handover.contracts import (
    CheckRequest,
    CheckResult,
    CloseTaskRequest,
    CloseTaskResult,
    ShiftReadiness,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

ShiftCode = Annotated[str, Path(min_length=1, max_length=80)]


def handover_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["handover"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.get(
        "/shifts/{service_date}/{shift_code}/readiness",
        operation_id="readShift",
        response_model=ShiftReadiness,
    )
    def shift(
        request: Request,
        response: Response,
        service_date: date,
        shift_code: ShiftCode,
        recipe_id: UUID | None = None,
    ) -> ShiftReadiness:
        subject, binding = reader(request)
        seen = service.read_shift(
            access, subject, binding, service_date, shift_code, recipe_id
        )
        reader(request)
        response.headers["cache-control"] = "no-store"
        return seen

    @router.post(
        "/shifts/{service_date}/{shift_code}/checks",
        operation_id="recordShiftCheck",
        response_model=CheckResult,
        status_code=201,
        responses={200: {"model": CheckResult, "description": "Earlier result"}},
    )
    def check(
        request: Request,
        response: Response,
        service_date: date,
        shift_code: ShiftCode,
        body: CheckRequest,
        key: IdempotencyKey,
    ) -> CheckResult:
        subject, binding = writer(request)
        done = service.record_check(
            access, subject, binding, key, service_date, shift_code, body
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/handover-tasks/{task_id}/close",
        operation_id="closeHandoverTask",
        response_model=CloseTaskResult,
        status_code=201,
        responses={200: {"model": CloseTaskResult, "description": "Earlier result"}},
    )
    def close(
        request: Request,
        response: Response,
        task_id: UUID,
        body: CloseTaskRequest,
        key: IdempotencyKey,
    ) -> CloseTaskResult:
        subject, binding = writer(request)
        done = service.close_task(access, subject, binding, key, task_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    return router
