"""HTTP route for the approved questions."""

from fastapi import APIRouter, Request, Response

from app.assist.gateway import gateway
from app.assist.photos.service import Route
from app.assist.questions import service
from app.assist.questions.contracts import Answer, Question
from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller


def question_router(access: Access, writer: Caller, route: Route = "off") -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["questions"], responses=ERRORS)
    service_of = gateway(route)

    @router.post("/questions", operation_id="askQuestion", response_model=Answer)
    def ask(request: Request, response: Response, body: Question) -> Answer:
        subject, binding = writer(request)
        found = service.ask(access, subject, binding, service_of, body)
        writer(request)
        response.headers["cache-control"] = "no-store"
        return found

    return router
