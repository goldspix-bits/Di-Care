"""HTTP route for the audit search. Like every read, it leaves an audit row itself."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from app.audit import service
from app.audit.contracts import AuditPage
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller


def audit_router(access: Access, reader: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["audit"], responses=ERRORS)

    @router.get("/audit", operation_id="searchAudit", response_model=AuditPage)
    def search(
        request: Request,
        since: AwareDatetime | None = None,
        until: AwareDatetime | None = None,
        person: UUID | None = None,
        object_ref: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        patient: UUID | None = None,
        refused_only: bool = False,
        before: Annotated[str | None, Query(max_length=100)] = None,
    ) -> AuditPage:
        subject, binding = reader(request)
        found = service.search(
            access, subject, binding, since, until, person, object_ref, patient,
            refused_only, before,
        )  # fmt: skip
        # Authenticate again after the work, as the session routes do.
        reader(request)
        return found

    return router
