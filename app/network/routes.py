"""HTTP route for the view over all centres."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from app.identity.access import Access
from app.network import service
from app.network.care import read_care
from app.network.contracts import (
    LotSearch,
    Network,
    NetworkCare,
    NetworkMoney,
    NetworkSupply,
)
from app.network.money import read_money
from app.network.supply import find_lot, read_supply
from app.sessions.routes import ERRORS, Caller


def network_router(access: Access, reader: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["network"], responses=ERRORS)

    @router.get("/network", operation_id="readNetwork", response_model=Network)
    def network(request: Request, response: Response) -> Network:
        subject, binding = reader(request)
        found = service.read_network(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/care", operation_id="readNetworkCare", response_model=NetworkCare
    )
    def care(request: Request, response: Response) -> NetworkCare:
        subject, binding = reader(request)
        found = read_care(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/money", operation_id="readNetworkMoney", response_model=NetworkMoney
    )
    def money(request: Request, response: Response) -> NetworkMoney:
        subject, binding = reader(request)
        found = read_money(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/supply",
        operation_id="readNetworkSupply",
        response_model=NetworkSupply,
    )
    def supply(request: Request, response: Response) -> NetworkSupply:
        subject, binding = reader(request)
        found = read_supply(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/lots", operation_id="findNetworkLot", response_model=LotSearch
    )
    def lots(
        request: Request,
        response: Response,
        lot_code: Annotated[str, Query(min_length=1, max_length=100)],
    ) -> LotSearch:
        subject, binding = reader(request)
        found = find_lot(access, subject, binding, lot_code)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
