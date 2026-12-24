"""HTTP routes for the reuse and the discard of dialyzers."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller, IdempotencyKey
from app.stock.reuse import service
from app.stock.reuse.contracts import (
    DialyzerCheck,
    DialyzerResult,
    DiscardRequest,
    PolicyResult,
    ReleaseTest,
    ReuseDecision,
    ReuseEnd,
    ReusePolicies,
    ReusePolicyRequest,
)

PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
Serial = Annotated[str, Path(pattern=PATTERN)]


def _saved(model: Any) -> dict[str, Any]:
    return dict(
        response_model=model,
        status_code=201,
        responses={200: {"model": model, "description": "Earlier result"}},
    )


def reuse_router(access: Access, reader: Caller, writer: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["reuse"], responses=ERRORS)

    # Authenticate again after the work, as the session routes do.

    def answer(request: Request, response: Response, done: tuple[Any, bool]) -> Any:
        writer(request)
        response.status_code = 201 if done[1] else 200
        return done[0]

    @router.get(
        "/reuse-policies",
        operation_id="readReusePolicies",
        response_model=ReusePolicies,
    )
    def policies(request: Request) -> ReusePolicies:
        subject, binding = reader(request)
        found = service.read_policies(access, subject, binding)
        reader(request)
        return found

    @router.post(
        "/reuse-policies", operation_id="requestReusePolicy", **_saved(PolicyResult)
    )
    def ask(
        request: Request,
        response: Response,
        body: ReusePolicyRequest,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.request_policy(access, subject, binding, key, body)
        return answer(request, response, done)

    @router.post(
        "/reuse-policies/{policy_id}/decision",
        operation_id="decideReusePolicy",
        **_saved(PolicyResult),
    )
    def decide(
        request: Request,
        response: Response,
        policy_id: UUID,
        body: ReuseDecision,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.decide_policy(access, subject, binding, key, policy_id, body)
        return answer(request, response, done)

    @router.post(
        "/reuse-policies/{policy_id}/end",
        operation_id="endReusePolicy",
        **_saved(PolicyResult),
    )
    def end(
        request: Request,
        response: Response,
        policy_id: UUID,
        body: ReuseEnd,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.decide_policy(access, subject, binding, key, policy_id, body)
        return answer(request, response, done)

    @router.post(
        "/serials/{serial}/release-tests",
        operation_id="recordReleaseTest",
        **_saved(DialyzerResult),
    )
    def tested(
        request: Request,
        response: Response,
        serial: Serial,
        body: ReleaseTest,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.record_test(access, subject, binding, key, serial.upper(), body)
        return answer(request, response, done)

    @router.post(
        "/serials/{serial}/discard",
        operation_id="discardDialyzer",
        **_saved(DialyzerResult),
    )
    def discard(
        request: Request,
        response: Response,
        serial: Serial,
        body: DiscardRequest,
        key: IdempotencyKey,
    ) -> Any:
        subject, binding = writer(request)
        done = service.discard(access, subject, binding, key, serial.upper(), body)
        return answer(request, response, done)

    @router.get(
        "/sessions/{session_id}/dialyzer-check",
        operation_id="checkDialyzer",
        response_model=DialyzerCheck,
    )
    def check(
        request: Request,
        session_id: UUID,
        serial: Annotated[str, Query(pattern=PATTERN)],
    ) -> DialyzerCheck:
        subject, binding = reader(request)
        found = service.check_dialyzer(
            access, subject, binding, session_id, serial.upper()
        )
        reader(request)
        return found

    return router
