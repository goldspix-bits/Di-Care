"""HTTP routes for devices and what they recorded offline."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from anyio import Semaphore
from fastapi import APIRouter, Depends, Request, Response

from app.hardware.service import note_contact
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.sync import service
from app.sync.contracts import (
    DeviceList,
    DeviceRequest,
    DeviceResult,
    Quarantine,
    RevokeRequest,
    SyncRequest,
    SyncResult,
    WorkingCopy,
)

EARLIER: dict[int | str, dict[str, Any]] = {
    200: {"model": DeviceResult, "description": "Earlier result"}
}
# After an outage the tablets of many centres send at once, and one process serves all.
# Two at a time empty the queue soonest, and a save at the ward hardly waits for them.
AT_ONCE = 2


def sync_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["sync"], responses=ERRORS)
    places = Semaphore(AT_ONCE)

    async def in_turn() -> AsyncIterator[None]:
        """The others wait here, where they hold no thread and no connection."""
        async with places:
            yield

    # Authenticate again after the work, as the session routes do.

    @router.post(
        "/devices/{device_id}/enrol",
        operation_id="enrolDevice",
        response_model=DeviceResult,
        status_code=201,
        responses=EARLIER,
    )
    def enrol(
        request: Request,
        response: Response,
        device_id: UUID,
        body: DeviceRequest,
        key: IdempotencyKey,
    ) -> DeviceResult:
        subject, binding = writer(request)
        done = service.enrol_device(access, subject, binding, key, device_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/devices/{device_id}/revoke",
        operation_id="revokeDevice",
        response_model=DeviceResult,
        status_code=201,
        responses=EARLIER,
    )
    def revoke(
        request: Request,
        response: Response,
        device_id: UUID,
        body: RevokeRequest,
        key: IdempotencyKey,
    ) -> DeviceResult:
        subject, binding = writer(request)
        done = service.revoke_device(access, subject, binding, key, device_id, body)
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.post(
        "/devices/{device_id}/sync",
        operation_id="syncDevice",
        response_model=SyncResult,
        dependencies=[Depends(in_turn)],
    )
    def sync(request: Request, device_id: UUID, body: SyncRequest) -> SyncResult:
        subject, binding = writer(request)
        done = service.sync(access, subject, binding, device_id, body)
        writer(request)
        return done

    @router.get(
        "/devices/{device_id}/copy",
        operation_id="readWorkingCopy",
        response_model=WorkingCopy,
    )
    def copy(request: Request, response: Response, device_id: UUID) -> WorkingCopy:
        subject, binding = reader(request)
        # Not in the contract, like the session that a page shows.
        proof = request.headers.get("x-device-proof")
        found = service.read_copy(access, subject, binding, device_id, proof)
        note_contact(access, binding, device_id)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get("/devices", operation_id="listDevices", response_model=DeviceList)
    def devices(request: Request, response: Response) -> DeviceList:
        subject, binding = reader(request)
        found = service.list_devices(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/sync/quarantine", operation_id="readQuarantine", response_model=Quarantine
    )
    def quarantine(request: Request, response: Response) -> Quarantine:
        subject, binding = reader(request)
        kept = service.read_quarantine(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return kept

    return router
