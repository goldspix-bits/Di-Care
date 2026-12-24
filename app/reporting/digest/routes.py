"""HTTP routes for the weekly digest. Making the first one is a job."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.reporting.digest import service
from app.reporting.digest.contracts import (
    Digest,
    DigestList,
    DigestResult,
    RevisionRequest,
    Rollup,
)
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def digest_router(
    access: Access, reader: Caller, writer: Caller, synthetic: bool = False
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/digests", tags=["digests"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do. A link gives
    # no access by itself, and access is checked on every download.

    @router.get("", operation_id="listDigests", response_model=DigestList)
    def digests(request: Request, response: Response) -> DigestList:
        subject, binding = reader(request)
        found = service.list_digests(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/weeks/{week_start}/rollup", operation_id="readRollup", response_model=Rollup
    )
    def rollup(request: Request, response: Response, week_start: date) -> Rollup:
        subject, binding = reader(request)
        found = service.read_rollup(access, subject, binding, week_start)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get("/{digest_id}", operation_id="readDigest", response_model=Digest)
    def digest(request: Request, response: Response, digest_id: UUID) -> Digest:
        subject, binding = reader(request)
        found = service.read_digest(access, subject, binding, digest_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/{digest_id}/pdf",
        operation_id="readDigestPdf",
        response_class=Response,
        responses={
            200: {
                "description": "The same digest as a document",
                "content": {
                    "application/pdf": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    def document(request: Request, digest_id: UUID) -> Response:
        subject, binding = reader(request)
        found = service.read_digest(access, subject, binding, digest_id)
        data = service.to_pdf(found, synthetic)
        reader(request)
        name = f"monday-digest-{found.week_start}-r{found.revision}.pdf"
        return Response(
            data,
            media_type="application/pdf",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{name}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post(
        "/weeks/{week_start}/revisions",
        operation_id="reviseDigest",
        response_model=DigestResult,
        status_code=201,
        responses={200: {"model": DigestResult, "description": "Earlier result"}},
    )
    def revise(
        request: Request,
        response: Response,
        week_start: date,
        body: RevisionRequest,
        key: IdempotencyKey,
    ) -> DigestResult:
        subject, binding = writer(request)
        done = service.revise_digest(access, subject, binding, key, week_start, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    return router
