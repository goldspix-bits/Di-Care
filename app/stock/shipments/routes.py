"""HTTP routes for goods sent between the places of an operator."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.availability.contracts import StockResult
from app.stock.availability.service import Done
from app.stock.shipments import service
from app.stock.shipments.contracts import (
    ArrivalRequest,
    SettlementRequest,
    ShipmentBoard,
    ShipmentRequest,
)

SAVED: dict[str, Any] = dict(
    response_model=StockResult,
    status_code=201,
    responses={200: {"model": StockResult, "description": "Earlier result"}},
)


def shipments_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1/shipments", tags=["shipments"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def finish(request: Request, response: Response, done: Done) -> StockResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("", operation_id="readShipments", response_model=ShipmentBoard)
    def board(request: Request) -> ShipmentBoard:
        subject, binding = reader(request)
        found = service.read_board(access, subject, binding)
        reader(request)
        return found

    @router.post("", operation_id="sendShipment", **SAVED)
    def send(
        request: Request, response: Response, body: ShipmentRequest, key: IdempotencyKey
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.send(access, subject, binding, key, body)
        return finish(request, response, done)

    @router.post("/{transfer_id}/arrival", operation_id="receiveShipment", **SAVED)
    def receive(
        request: Request,
        response: Response,
        transfer_id: UUID,
        body: ArrivalRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.receive(access, subject, binding, key, transfer_id, body)
        return finish(request, response, done)

    @router.post("/{transfer_id}/settlement", operation_id="settleShipment", **SAVED)
    def settle(
        request: Request,
        response: Response,
        transfer_id: UUID,
        body: SettlementRequest,
        key: IdempotencyKey,
    ) -> StockResult:
        subject, binding = writer(request)
        done = service.settle(access, subject, binding, key, transfer_id, body)
        return finish(request, response, done)

    return router
