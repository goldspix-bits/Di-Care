"""HTTP routes for the files of a public scheme."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.concurrency import run_in_threadpool

from app.finance.scheme import service
from app.finance.scheme.contracts import SchemeFiles, SchemeResult, SchemeRows
from app.finance.scheme.policy import SchemeIntake
from app.identity.access import Access
from app.identity.errors import error
from app.sessions.routes import (
    ERRORS,
    Caller,
    IdempotencyKey,
    TooLarge,
    is_csv,
    read_body,
)


def scheme_router(
    access: Access, reader: Caller, writer: Caller, intake: SchemeIntake | None = None
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/scheme-files", tags=["scheme"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "",
        operation_id="sendSchemeFile",
        response_model=SchemeResult,
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"text/csv": {"schema": {"type": "string"}}},
            }
        },
        responses={200: {"model": SchemeResult, "description": "Earlier result"}},
    )
    async def send(
        request: Request,
        response: Response,
        key: IdempotencyKey,
        occurred_at: Annotated[AwareDatetime, Query()],
    ) -> SchemeResult | JSONResponse:
        subject, binding = writer(request)
        if not is_csv(request):
            return error(415, "invalid_content_type")
        content: bytes | None
        try:
            content = await read_body(request)
        except TooLarge:
            content = None
        done = await run_in_threadpool(
            service.take_file,
            access,
            subject,
            binding,
            key,
            occurred_at,
            content,
            intake,
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("", operation_id="listSchemeFiles", response_model=SchemeFiles)
    def files(request: Request, response: Response) -> SchemeFiles:
        subject, binding = reader(request)
        found = service.read_files(access, subject, binding, intake)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/{import_id}", operation_id="readSchemeFile", response_model=SchemeRows
    )
    def rows(request: Request, response: Response, import_id: UUID) -> SchemeRows:
        subject, binding = reader(request)
        found = service.read_rows(access, subject, binding, import_id, intake)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
