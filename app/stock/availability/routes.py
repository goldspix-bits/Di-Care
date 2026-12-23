"""HTTP routes for usable stock, reservations, holds and transfers."""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.availability import service
from app.stock.availability.contracts import (
    Availability,
    CancelRequest,
    LiftRequest,
    ReceiveRequest,
    ReserveRequest,
    SendRequest,
    StockHoldRequest,
    StockResult,
    TransferList,
)

REPEATED: dict[int | str, dict[str, Any]] = {
    200: {"model": StockResult, "description": "Earlier result"}
}


def availability_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["availability"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def finish(request: Request, response: Response, done: service.Done) -> StockResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get(
        "/availability", operation_id="readAvailability", response_model=Availability
    )
    def availability(
        request: Request, response: Response, day: date | None = None
    ) -> Availability:
        subject, binding = reader(request)
        found = service.read_availability(access, subject, binding, day)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get("/transfers", operation_id="readTransfers", response_model=TransferList)
    def transfers(request: Request) -> TransferList:
        subject, binding = reader(request)
        found = service.read_transfers(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/reservations",
        operation_id="reserveStock",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def reserve(
        request: Request,
        response: Response,
        body: ReserveRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.reserve(access, subject, binding, key, body)
        return finish(request, response, done)

    @router.post(
        "/reservations/{reservation_id}/cancel",
        operation_id="cancelReservation",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def cancel_reservation(
        request: Request,
        response: Response,
        reservation_id: UUID,
        body: CancelRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.cancel_reservation(
            access, subject, binding, key, reservation_id, body
        )
        return finish(request, response, done)

    @router.post(
        "/lots/{lot_id}/holds",
        operation_id="holdLot",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def hold_lot(
        request: Request,
        response: Response,
        lot_id: UUID,
        body: StockHoldRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.hold_lot(access, subject, binding, key, lot_id, body)
        return finish(request, response, done)

    @router.post(
        "/stock-holds/{hold_id}/lift",
        operation_id="liftStockHold",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def lift_hold(
        request: Request,
        response: Response,
        hold_id: UUID,
        body: LiftRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.lift_hold(access, subject, binding, key, hold_id, body)
        return finish(request, response, done)

    @router.post(
        "/transfers",
        operation_id="sendTransfer",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def send_transfer(
        request: Request,
        response: Response,
        body: SendRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.send_transfer(access, subject, binding, key, body)
        return finish(request, response, done)

    @router.post(
        "/transfers/{transfer_id}/receive",
        operation_id="receiveTransfer",
        response_model=StockResult,
        status_code=201,
        responses=REPEATED,
    )
    def receive_transfer(
        request: Request,
        response: Response,
        transfer_id: UUID,
        body: ReceiveRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.receive_transfer(
            access, subject, binding, key, transfer_id, body
        )
        return finish(request, response, done)

    return router
