"""HTTP routes for the reports about this installation."""

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.usage import service
from app.usage.contracts import UsageDecision, UsageResult, UsageView
from app.usage.policy import UsagePolicy


def usage_router(
    access: Access, reader: Caller, writer: Caller, policy: UsagePolicy
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["usage"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.get(
        "/usage-reporting", operation_id="readUsageReporting", response_model=UsageView
    )
    def view(request: Request, response: Response) -> UsageView:
        subject, binding = reader(request)
        found = service.read_usage(access, subject, binding, policy)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post(
        "/usage-reporting",
        operation_id="chooseUsageReporting",
        response_model=UsageResult,
        status_code=201,
        responses={200: {"model": UsageResult, "description": "Earlier result"}},
    )
    def choose(
        request: Request, response: Response, body: UsageDecision, key: IdempotencyKey
    ) -> UsageResult:
        subject, binding = writer(request)
        result, created = service.choose_usage(
            access, subject, binding, key, body, policy
        )
        writer(request)
        response.status_code = 201 if created else 200
        return result

    return router
