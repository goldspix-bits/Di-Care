"""HTTP routes for printed labels and goods sent back."""

from typing import Any

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.sessions.contracts import Serial
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.warehouse import service
from app.stock.warehouse.contracts import (
    LabelResult,
    LabelView,
    ReprintRequest,
    SupplierReturnRequest,
    SupplierReturnResult,
    SupplierReturns,
)


def _saved(model: type) -> dict[str, Any]:
    return dict(
        response_model=model,
        status_code=201,
        responses={200: {"model": model, "description": "Earlier result"}},
    )


def warehouse_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["warehouse"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    @router.get("/labels/{serial}", operation_id="readLabel", response_model=LabelView)
    def label(request: Request, serial: Serial) -> LabelView:
        subject, binding = reader(request)
        found = service.read_label(access, subject, binding, serial)
        reader(request)
        return found

    @router.post(
        "/labels/{serial}/reprints", operation_id="reprintLabel", **_saved(LabelResult)
    )
    def reprint(
        request: Request,
        response: Response,
        serial: Serial,
        body: ReprintRequest,
        key: IdempotencyKey,
    ) -> LabelResult:
        subject, binding = writer(request)
        result, created = service.reprint(access, subject, binding, key, serial, body)
        writer(request)
        response.status_code = 201 if created else 200
        return result

    @router.get(
        "/supplier-returns",
        operation_id="readSupplierReturns",
        response_model=SupplierReturns,
    )
    def returns(request: Request) -> SupplierReturns:
        subject, binding = reader(request)
        found = service.read_returns(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/supplier-returns",
        operation_id="returnGoods",
        **_saved(SupplierReturnResult),
    )
    def return_goods(
        request: Request,
        response: Response,
        body: SupplierReturnRequest,
        key: IdempotencyKey,
    ) -> SupplierReturnResult:
        subject, binding = writer(request)
        result, created = service.return_goods(access, subject, binding, key, body)
        writer(request)
        response.status_code = 201 if created else 200
        return result

    return router
