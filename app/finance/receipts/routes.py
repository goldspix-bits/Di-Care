"""HTTP routes for the files of bills."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.concurrency import run_in_threadpool

from app.finance.receipts import service
from app.finance.receipts.contracts import EvidenceResult, ExpenseDetails
from app.identity.access import Access
from app.identity.errors import error
from app.sessions.routes import ERRORS, Caller, IdempotencyKey, TooLarge, read_body

_FILE = {"schema": {"type": "string", "format": "binary"}}


def receipt_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["expenses"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/evidence",
        operation_id="keepEvidence",
        response_model=EvidenceResult,
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": _FILE},
            }
        },
        responses={200: {"model": EvidenceResult, "description": "Earlier result"}},
    )
    async def keep(
        request: Request,
        response: Response,
        key: IdempotencyKey,
        occurred_at: Annotated[AwareDatetime, Query()],
    ) -> EvidenceResult | JSONResponse:
        subject, binding = writer(request)
        try:
            content = await read_body(request, service.MAX_BYTES)
        except TooLarge:
            return error(413, "file_too_large")
        done = await run_in_threadpool(
            service.keep_file, access, subject, binding, key, occurred_at, content
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/evidence/{evidence_id}",
        operation_id="readEvidence",
        response_class=Response,
        responses={
            200: {
                "description": "The file as it was sent",
                "content": {"application/octet-stream": _FILE},
            }
        },
    )
    def show(request: Request, evidence_id: UUID) -> Response:
        subject, binding = reader(request)
        media, content = service.read_file(access, subject, binding, evidence_id)
        reader(request)
        return Response(
            content,
            media_type=media,
            headers={
                "Cache-Control": "no-store",
                # Opened on its own, it can run nothing.
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Content-Disposition": "attachment",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get(
        "/expense-details",
        operation_id="listExpenseDetails",
        response_model=ExpenseDetails,
    )
    def details(request: Request, response: Response) -> ExpenseDetails:
        subject, binding = reader(request)
        found = service.read_details(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
