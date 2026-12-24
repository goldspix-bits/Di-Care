"""HTTP route for the names of a place."""

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.names import service
from app.names.contracts import Names
from app.sessions.routes import ERRORS, Caller


def name_router(access: Access, reader: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["names"], responses=ERRORS)

    @router.get("/names", operation_id="readNames", response_model=Names)
    def names(request: Request, response: Response) -> Names:
        subject, binding = reader(request)
        found = service.read_names(access, subject, binding)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
