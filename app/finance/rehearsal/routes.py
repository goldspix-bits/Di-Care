"""HTTP routes for exercises with made-up money. They store nothing."""

from fastapi import APIRouter, Request

from app.finance.rehearsal import sums
from app.finance.rehearsal.contracts import (
    PackageExercise,
    PackageOutcome,
    ShareExercise,
    ShareOutcome,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller


def exercise_router(access: Access, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/exercises", tags=["exercises"], responses=ERRORS)

    def allowed(request: Request) -> None:
        subject, binding = writer(request)
        access.read(subject, binding, "finance.rehearse")

    @router.post("/share", operation_id="rehearseShare", response_model=ShareOutcome)
    def share(request: Request, body: ShareExercise) -> ShareOutcome:
        allowed(request)
        return sums.share(body)

    @router.post(
        "/package", operation_id="rehearsePackage", response_model=PackageOutcome
    )
    def package(request: Request, body: PackageExercise) -> PackageOutcome:
        allowed(request)
        return sums.package(body)

    return router
