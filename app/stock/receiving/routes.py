"""HTTP routes for items, deliveries and labels."""

from typing import Any

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.receiving import service
from app.stock.receiving.contracts import (
    AddItemRequest,
    ItemList,
    ReceiptList,
    ReceiveGoodsRequest,
    ReceivingResult,
)

REPEATED: dict[int | str, dict[str, Any]] = {
    200: {"model": ReceivingResult, "description": "Earlier result"}
}


def receiving_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["receiving"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def finish(
        request: Request, response: Response, done: service.Done
    ) -> ReceivingResult:
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    @router.get("/stock-items", operation_id="readStockItems", response_model=ItemList)
    def items(request: Request) -> ItemList:
        subject, binding = reader(request)
        found = service.read_items(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/stock-items",
        operation_id="addStockItem",
        response_model=ReceivingResult,
        status_code=201,
        responses=REPEATED,
    )
    def add_item(
        request: Request, response: Response, body: AddItemRequest, key: IdempotencyKey
    ) -> ReceivingResult:
        subject, binding = writer(request)
        done = service.add_item(access, subject, binding, key, body)
        return finish(request, response, done)

    @router.get(
        "/goods-receipts", operation_id="readGoodsReceipts", response_model=ReceiptList
    )
    def receipts(request: Request) -> ReceiptList:
        subject, binding = reader(request)
        found = service.read_receipts(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/goods-receipts",
        operation_id="receiveGoods",
        response_model=ReceivingResult,
        status_code=201,
        responses=REPEATED,
    )
    def receive(
        request: Request,
        response: Response,
        body: ReceiveGoodsRequest,
        key: IdempotencyKey,
    ) -> ReceivingResult:
        subject, binding = writer(request)
        done = service.receive_goods(access, subject, binding, key, body)
        return finish(request, response, done)

    return router
