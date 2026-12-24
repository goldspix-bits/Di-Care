"""HTTP routes for tablets, scanners and printers."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.hardware import service
from app.hardware.contracts import (
    AcknowledgeRequest,
    FaultySettled,
    HardwareBoard,
    HardwareFault,
    HardwareRequest,
    HardwareResult,
    ReplacementSent,
    ReplacementTested,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def hardware_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/hardware", tags=["hardware"], responses=ERRORS)
    saved: dict[str, Any] = dict(
        response_model=HardwareResult,
        status_code=201,
        responses={200: {"model": HardwareResult, "description": "Earlier result"}},
    )

    # Authenticate again after the work, as the session routes do.
    def run(
        request: Request, response: Response, step: service.Step, key: UUID,
        body: Any, target: UUID | None = None,
    ) -> HardwareResult:  # fmt: skip
        subject, binding = writer(request)
        result, created = service.change(
            access, subject, binding, key, step, body, body.recorded_at, target
        )
        writer(request)
        response.status_code = 201 if created else 200
        return result

    @router.get("", operation_id="readHardware", response_model=HardwareBoard)
    def board(request: Request) -> HardwareBoard:
        subject, binding = reader(request)
        found = service.board(access, subject, binding)
        reader(request)
        return found

    @router.post("", operation_id="registerHardware", **saved)
    def add(
        request: Request,
        response: Response,
        body: HardwareRequest,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "add", key, body)

    @router.post("/faults", operation_id="reportFault", **saved)
    def report(
        request: Request,
        response: Response,
        body: HardwareFault,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "report", key, body)

    @router.post(
        "/faults/{case_id}/acknowledgement", operation_id="acknowledgeFault", **saved
    )
    def acknowledge(
        request: Request,
        response: Response,
        case_id: UUID,
        body: AcknowledgeRequest,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "acknowledge", key, body, case_id)

    @router.post(
        "/faults/{case_id}/replacement", operation_id="sendReplacement", **saved
    )
    def send(
        request: Request,
        response: Response,
        case_id: UUID,
        body: ReplacementSent,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "send", key, body, case_id)

    @router.post("/faults/{case_id}/test", operation_id="closeFault", **saved)
    def close(
        request: Request,
        response: Response,
        case_id: UUID,
        body: ReplacementTested,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "close", key, body, case_id)

    @router.post("/faults/{case_id}/settlement", operation_id="settleFaulty", **saved)
    def settle(
        request: Request,
        response: Response,
        case_id: UUID,
        body: FaultySettled,
        key: IdempotencyKey,
    ) -> HardwareResult:
        return run(request, response, "settle", key, body, case_id)

    return router
