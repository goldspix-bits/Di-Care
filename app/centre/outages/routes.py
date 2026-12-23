"""HTTP routes for faults and returns."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.centre.outages import service
from app.centre.outages.contracts import (
    FaultList,
    FaultRequest,
    FaultResult,
    ReturnRequest,
)
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey


def outage_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["outages"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/assets/{asset_id}/outages",
        operation_id="openOutage",
        response_model=FaultResult,
        status_code=201,
        responses={200: {"model": FaultResult, "description": "Earlier result"}},
    )
    def take_out(
        request: Request,
        response: Response,
        asset_id: UUID,
        body: FaultRequest,
        key: IdempotencyKey,
    ) -> FaultResult:
        subject, binding = writer(request)
        done = service.open_fault(access, subject, binding, key, asset_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/outages/{fault_id}/return",
        operation_id="returnAsset",
        response_model=FaultResult,
        status_code=201,
        responses={200: {"model": FaultResult, "description": "Earlier result"}},
    )
    def give_back(
        request: Request,
        response: Response,
        fault_id: UUID,
        body: ReturnRequest,
        key: IdempotencyKey,
    ) -> FaultResult:
        subject, binding = writer(request)
        done = service.return_asset(access, subject, binding, key, fault_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/outages", operation_id="readOutages", response_model=FaultList)
    def listed(request: Request) -> FaultList:
        subject, binding = reader(request)
        found = service.read_faults(access, subject, binding)
        reader(request)
        return found

    return router
