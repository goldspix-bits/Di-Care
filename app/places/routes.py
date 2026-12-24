"""HTTP routes for places, their names and their look."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.identity.access import Access
from app.places import service
from app.places.contracts import (
    PlaceDecision,
    PlaceRequest,
    PlaceResult,
    PlaceView,
    SettingsChange,
    SettingsRestore,
)
from app.sessions.routes import ERRORS, Caller, IdempotencyKey

SAVED: dict[str, Any] = dict(
    response_model=PlaceResult,
    status_code=201,
    responses={200: {"model": PlaceResult, "description": "Earlier result"}},
)


def place_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["places"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(request: Request, response: Response, done: service.Done) -> PlaceResult:
        writer(request)
        result, created = done
        response.status_code = 201 if created else 200
        return result

    @router.get("/place", operation_id="readPlace", response_model=PlaceView)
    def place(request: Request) -> PlaceView:
        subject, binding = reader(request)
        found = service.read_place(access, subject, binding)
        reader(request)
        return found

    @router.post("/place/settings", operation_id="changePlaceSettings", **SAVED)
    def change(
        request: Request, response: Response, body: SettingsChange, key: IdempotencyKey
    ) -> PlaceResult:
        subject, binding = writer(request)
        done = service.save_settings(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post(
        "/place/settings/restore", operation_id="restorePlaceSettings", **SAVED
    )
    def restore(
        request: Request, response: Response, body: SettingsRestore, key: IdempotencyKey
    ) -> PlaceResult:
        subject, binding = writer(request)
        done = service.save_settings(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post("/place-requests", operation_id="requestPlace", **SAVED)
    def ask(
        request: Request, response: Response, body: PlaceRequest, key: IdempotencyKey
    ) -> PlaceResult:
        subject, binding = writer(request)
        done = service.request_place(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post(
        "/place-requests/{request_id}/decision", operation_id="decidePlace", **SAVED
    )
    def decide(
        request: Request,
        response: Response,
        request_id: UUID,
        body: PlaceDecision,
        key: IdempotencyKey,
    ) -> PlaceResult:
        subject, binding = writer(request)
        done = service.decide_place(access, subject, binding, key, request_id, body)
        return answer(request, response, done)

    return router
