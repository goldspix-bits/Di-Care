"""HTTP routes for proposals from photos."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.concurrency import run_in_threadpool

from app.assist.gateway import Reader, gateway
from app.assist.photos import service
from app.assist.photos.contracts import (
    EvidenceReadRequest,
    PhotoList,
    PhotoResult,
    PhotoReviewRequest,
)
from app.finance.receipts.service import MAX_BYTES
from app.identity.access import Access
from app.identity.errors import error
from app.sessions.routes import ERRORS, Caller, IdempotencyKey, TooLarge, read_body

COMMAND: dict[str, Any] = dict(
    response_model=PhotoResult,
    status_code=201,
    responses={200: {"model": PhotoResult, "description": "Earlier result"}},
)
PICTURE: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/octet-stream": {
                "schema": {"type": "string", "format": "binary"}
            }
        },
    }
}


def photo_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    route: service.Route = "off",
    instead: Reader | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/photos", tags=["photos"], responses=ERRORS)
    service_of = instead or gateway(route)

    # Authenticate again after the work, as the session routes do.

    def answer(request: Request, response: Response, done: service.Done) -> PhotoResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post("", operation_id="readPhoto", openapi_extra=PICTURE, **COMMAND)
    async def read(
        request: Request,
        response: Response,
        key: IdempotencyKey,
        kind: Annotated[
            Literal["label", "meter", "stock_count", "supplier_document"], Query()
        ],
        occurred_at: Annotated[AwareDatetime, Query()],
    ) -> PhotoResult | JSONResponse:
        subject, binding = writer(request)
        try:
            content = await read_body(request, MAX_BYTES)
        except TooLarge:
            return error(413, "file_too_large")
        done = await run_in_threadpool(
            service.read_photo,
            access,
            subject,
            binding,
            service_of,
            key,
            occurred_at,
            kind,
            content,
        )
        return answer(request, response, done)

    @router.post("/evidence", operation_id="readBillPhoto", **COMMAND)
    def bill(
        request: Request,
        response: Response,
        body: EvidenceReadRequest,
        key: IdempotencyKey,
    ) -> PhotoResult:
        subject, binding = writer(request)
        done = service.read_evidence(
            access,
            subject,
            binding,
            service_of,
            key,
            body.requested_at,
            body.evidence_id,
        )
        return answer(request, response, done)

    @router.post("/{photo_id}/review", operation_id="reviewPhoto", **COMMAND)
    def review(
        request: Request,
        response: Response,
        photo_id: UUID,
        body: PhotoReviewRequest,
        key: IdempotencyKey,
    ) -> PhotoResult:
        subject, binding = writer(request)
        done = service.review_photo(access, subject, binding, key, photo_id, body)
        return answer(request, response, done)

    @router.get("", operation_id="listPhotos", response_model=PhotoList)
    def photos(request: Request, response: Response) -> PhotoList:
        subject, binding = reader(request)
        found = service.list_photos(access, subject, binding, route)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
