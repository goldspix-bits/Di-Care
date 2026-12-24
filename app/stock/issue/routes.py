"""HTTP routes for accepted uses and stock lookups."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.identity.access import Access
from app.sessions.contracts import Serial
from app.sessions.routes import (
    ERRORS,
    Caller,
    IdempotencyKey,
    IfMatch,
    session_version,
)
from app.stock.issue import service
from app.stock.issue.contracts import (
    KitList,
    LotList,
    ReplacementRequest,
    SerialView,
    UseRequest,
    UseResult,
    UseView,
)


def issue_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["stock"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/sessions/{session_id}/uses",
        operation_id="recordUse",
        response_model=UseResult,
        status_code=201,
        responses={200: {"model": UseResult, "description": "Earlier result"}},
    )
    def record(
        request: Request,
        response: Response,
        session_id: UUID,
        body: UseRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> UseResult:
        subject, binding = writer(request)
        done = service.record_use(
            access, subject, binding, key, session_id, session_version(version), body
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/sessions/{session_id}/replacements",
        operation_id="replaceDialyzer",
        response_model=UseResult,
        status_code=201,
        responses={200: {"model": UseResult, "description": "Earlier result"}},
    )
    def replace(
        request: Request,
        response: Response,
        session_id: UUID,
        body: ReplacementRequest,
        key: IdempotencyKey,
        version: IfMatch,
    ) -> UseResult:
        subject, binding = writer(request)
        done = service.replace_dialyzer(
            access, subject, binding, key, session_id, session_version(version), body
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/sessions/{session_id}/use", operation_id="readUse", response_model=UseView
    )
    def use(request: Request, session_id: UUID) -> UseView:
        subject, binding = reader(request)
        view = service.read_use(access, subject, binding, session_id)
        reader(request)
        return view

    @router.get(
        "/serials/{serial}", operation_id="readSerial", response_model=SerialView
    )
    def serial_unit(request: Request, serial: Serial) -> SerialView:
        subject, binding = reader(request)
        view = service.read_serial(access, subject, binding, serial)
        reader(request)
        return view

    @router.get("/lots", operation_id="findLots", response_model=LotList)
    def lots(
        request: Request, code: Annotated[str, Query(min_length=1, max_length=200)]
    ) -> LotList:
        subject, binding = reader(request)
        found = service.find_lots(access, subject, binding, code)
        reader(request)
        return found

    @router.get("/kits", operation_id="readKits", response_model=KitList)
    def kits(request: Request) -> KitList:
        subject, binding = reader(request)
        found = service.read_kits(access, subject, binding)
        reader(request)
        return found

    return router
