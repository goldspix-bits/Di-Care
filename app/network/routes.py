"""HTTP route for the view over all centres."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response

from app.identity.access import Access, Binding
from app.network import prepared
from app.network.care import read_care
from app.network.contracts import (
    LotSearch,
    Network,
    NetworkCare,
    NetworkMoney,
    NetworkSupply,
)
from app.network.money import read_money
from app.network.prepared import Page
from app.network.service import read_network
from app.network.supply import find_lot, read_supply
from app.sessions.routes import ERRORS, Caller

LIVE: dict[Page, Any] = {
    "network": read_network,
    "care": read_care,
    "money": read_money,
    "supply": read_supply,
}


def network_router(
    access: Access, reader: Caller, figures: Literal["live", "prepared"] = "live"
) -> APIRouter:
    def page(name: Page, subject: str, binding: Binding) -> Any:
        if figures == "prepared":
            return prepared.read(access, subject, binding, name)
        return LIVE[name](access, subject, binding)

    router = APIRouter(prefix="/api/v1", tags=["network"], responses=ERRORS)

    @router.get("/network", operation_id="readNetwork", response_model=Network)
    def network(request: Request, response: Response) -> Network:
        subject, binding = reader(request)
        found: Network = page("network", subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/care", operation_id="readNetworkCare", response_model=NetworkCare
    )
    def care(request: Request, response: Response) -> NetworkCare:
        subject, binding = reader(request)
        found: NetworkCare = page("care", subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.get(
        "/network/money", operation_id="readNetworkMoney", response_model=NetworkMoney
    )
    def money(request: Request, response: Response) -> NetworkMoney:
        subject, binding = reader(request)
        found: NetworkMoney = page("money", subject, binding)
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
        found: NetworkSupply = page("supply", subject, binding)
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
