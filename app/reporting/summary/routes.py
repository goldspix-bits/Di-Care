"""HTTP routes for the read-only centre summary."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.reporting.summary import service
from app.reporting.summary.contracts import SummaryResult
from app.sessions.routes import ERRORS, Caller


def summary_router(
    access: Access, reader: Caller, synthetic: bool = False
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/summaries", tags=["summaries"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do. A link gives
    # no access by itself, and access is checked on every download.

    @router.get("/{run_id}", operation_id="readSummary", response_model=SummaryResult)
    def summary(request: Request, run_id: UUID) -> SummaryResult:
        subject, binding = reader(request)
        found = service.read_summary(access, subject, binding, run_id)
        reader(request)
        return found

    @router.get(
        "/{run_id}/pdf",
        operation_id="readSummaryPdf",
        response_class=Response,
        responses={
            200: {
                "description": "The same summary as a document",
                "content": {
                    "application/pdf": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    def document(request: Request, run_id: UUID) -> Response:
        subject, binding = reader(request)
        found = service.read_summary(access, subject, binding, run_id).summary
        data = service.to_pdf(found, synthetic)
        reader(request)
        name = f"centre-summary-{found.run.week_start}-{str(run_id)[-8:]}.pdf"
        return Response(
            data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
