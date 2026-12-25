"""HTTP route for the view over all centres."""

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.network import service
from app.network.care import read_care
from app.network.contracts import Network, NetworkCare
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

    return router
