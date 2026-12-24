"""HTTP routes for weekly metric runs."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.identity.access import Access
from app.reporting.metrics import service
from app.reporting.metrics.contracts import (
    MetricRun,
    MetricSessionPage,
    RunRequest,
    RunResult,
)
from app.reporting.metrics.rules import Metric
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def metric_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/runs",
        operation_id="runMetricWeek",
        response_model=RunResult,
        status_code=201,
        responses={200: {"model": RunResult, "description": "Earlier result"}},
    )
    def run(
        request: Request, response: Response, body: RunRequest, key: IdempotencyKey
    ) -> RunResult:
        subject, binding = writer(request)
        done = service.run_week(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/weeks/{week_start}", operation_id="readMetricWeek", response_model=MetricRun
    )
    def week(request: Request, week_start: date) -> MetricRun:
        subject, binding = reader(request)
        found = service.read_week(access, subject, binding, week_start)
        reader(request)
        return found

    @router.get(
        "/runs/{run_id}", operation_id="readMetricRun", response_model=MetricRun
    )
    def one(request: Request, run_id: UUID) -> MetricRun:
        subject, binding = reader(request)
        found = service.read_run(access, subject, binding, run_id)
        reader(request)
        return found

    @router.get(
        "/runs/{run_id}/sessions",
        operation_id="readMetricSessions",
        response_model=MetricSessionPage,
    )
    def sessions(
        request: Request,
        run_id: UUID,
        metric: Metric,
        counted: bool | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE)] = 100,
    ) -> MetricSessionPage:
        subject, binding = reader(request)
        page = service.read_sessions(
            access, subject, binding, run_id, metric, counted, cursor, limit
        )
        reader(request)
        return page

    return router
