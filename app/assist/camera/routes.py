"""HTTP routes for the camera trial."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.concurrency import run_in_threadpool

from app.assist.camera import service
from app.assist.camera.contracts import CameraResult, CameraTrials
from app.assist.camera.policy import Camera
from app.assist.gateway import gateway
from app.assist.photos.routes import PICTURE
from app.assist.photos.service import Route
from app.finance.receipts.service import MAX_BYTES
from app.identity.access import Access
from app.identity.errors import error
from app.sessions.routes import ERRORS, Caller, IdempotencyKey, TooLarge, read_body


def camera_router(
    access: Access,
    reader: Caller,
    writer: Caller,
    route: Route = "off",
    cameras: tuple[Camera, ...] = (),
) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/camera-trial", tags=["camera trial"], responses=ERRORS
    )
    service_of = gateway(route)

    # Authenticate again after the work, as the session routes do.

    @router.get("", operation_id="readCameraTrial", response_model=CameraTrials)
    def trials(request: Request, response: Response) -> CameraTrials:
        subject, binding = reader(request)
        found = service.read_trials(access, subject, binding, cameras)
        reader(request)
        response.headers["cache-control"] = "no-store"
        return found

    @router.post(
        "/{camera}/images",
        operation_id="sendCameraImage",
        response_model=CameraResult,
        status_code=201,
        openapi_extra=PICTURE,
        responses={200: {"model": CameraResult, "description": "Earlier result"}},
    )
    async def image(
        request: Request,
        response: Response,
        camera: str,
        key: IdempotencyKey,
        taken_at: Annotated[AwareDatetime, Query()],
    ) -> CameraResult | JSONResponse:
        subject, binding = writer(request)
        try:
            content = await read_body(request, MAX_BYTES)
        except TooLarge:
            return error(413, "file_too_large")
        done = await run_in_threadpool(
            service.take_image,
            access,
            subject,
            binding,
            service_of,
            cameras,
            key,
            camera,
            taken_at,
            content,
        )
        writer(request)
        response.status_code = 201 if done.created else 200
        return done.result

    return router
