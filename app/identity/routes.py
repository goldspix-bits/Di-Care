"""Optional read-only identity surface, served under the application's origin."""

import time
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from app.identity.access import (
    Access,
    Authorizer,
    FixedRoles,
    PolicyUnavailable,
    Selection,
)
from app.identity.oidc import Challenge, InvalidLogin, Provider, Settings
from app.identity.sessions import Session, Sessions
from app.roster.preview import MAX_BYTES, PreviewError
from app.roster.service import ScopedPreview, scoped_preview


def error(status: int, code: str, retry: str = "never") -> JSONResponse:
    return JSONResponse(
        dict(code=code, correlation_id=str(uuid4()), retry=retry, fields=[]),
        status_code=status,
    )


def create_identity_app(
    settings: Settings, engine: Engine, policy: Authorizer | None = None
) -> FastAPI:
    app = FastAPI(
        title="Di-Care identity",
        openapi_url="/api/v1/identity/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    access = Access(
        engine,
        settings.issuer,
        settings.bindings,
        FixedRoles() if policy is None else policy,
    )
    provider = Provider(settings)
    sessions = Sessions()
    secure = not settings.local_demo
    cookie = "__Host-di-care" if secure else "di-care-demo"

    def token(request: Request) -> str:
        return request.cookies.get(cookie, "")

    def set_cookie(response: Response, entry: Challenge | Session, value: str) -> None:
        response.set_cookie(
            cookie,
            value,
            max_age=max(1, int(entry.expires - time.time())),
            secure=secure,
            httponly=True,
            samesite="lax",
        )
        response.headers["Clear-Site-Data"] = '"cache", "storage"'

    def require_origin(request: Request) -> None:
        if request.headers.get("origin") != settings.origin:
            raise PermissionError

    def authenticated_post(request: Request) -> Session:
        require_origin(request)
        session = sessions.current(token(request))
        if request.headers.get("x-csrf-token") != session.csrf:
            raise PermissionError
        return session

    @app.exception_handler(RequestValidationError)
    async def malformed(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error(422, "invalid_request")

    @app.middleware("http")
    async def protect(request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            response = await call_next(request)
        except InvalidLogin:
            response = error(401, "login_required")
        except PermissionError:
            response = error(403, "forbidden")
        except (PolicyUnavailable, SQLAlchemyError, httpx.HTTPError, ValueError):
            response = error(503, "identity_unavailable", "later")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.post("/api/v1/auth/login", status_code=303)
    def login(request: Request) -> Response:
        """Login or switch user. Revoke the previous cookie before contacting the issuer."""
        require_origin(request)
        challenge = Challenge()
        pending = sessions.issue(challenge, token(request))
        response = RedirectResponse(provider.begin(challenge), status_code=303)
        set_cookie(response, challenge, pending)
        return response

    @app.get("/callback")
    def callback(
        request: Request, response: Response, code: str, state: str
    ) -> dict[str, str]:
        challenge = sessions.consume(token(request), state)
        identity = provider.finish(challenge, code)
        access.contexts(identity.subject)
        session = Session(identity)
        set_cookie(response, session, sessions.issue(session, token(request)))
        return {"csrf": session.csrf}

    @app.get("/api/v1/me/contexts")
    def contexts(request: Request) -> list[Selection]:
        session = sessions.current(token(request))
        choices = access.contexts(session.identity.subject)
        sessions.current(token(request))
        return choices

    @app.get("/api/v1/me")
    def profile(request: Request) -> dict[str, object]:
        session = sessions.current(token(request))
        choices = access.contexts(session.identity.subject)
        binding = session.binding
        if binding is not None and binding.selection not in choices:
            raise PermissionError
        actions = {}
        if binding is not None:
            for action in ("site.read", "roster.preview"):
                try:
                    access.read(session.identity.subject, binding, action)
                    actions[action] = True
                except PermissionError:
                    actions[action] = False
        sessions.current(token(request))
        return {
            "account_id": session.identity.subject,
            "expires_at": session.expires,
            "context": binding.selection if binding else None,
            "actions": actions,
        }

    @app.post("/api/v1/me/context")
    def select(
        request: Request, response: Response, selection: Selection
    ) -> dict[str, str]:
        session = authenticated_post(request)
        subject = session.identity.subject
        for binding in settings.bindings:
            if binding.subject == subject and binding.selection == selection:
                access.read(subject, binding, "context.select")
                selected = Session(session.identity, binding)
                set_cookie(response, selected, sessions.issue(selected, token(request)))
                return {"csrf": selected.csrf}
        raise PermissionError

    @app.get("/api/v1/sites/{site_id}")
    def site(
        request: Request,
        site_id: UUID,
        operator_id: UUID,
        entity_id: UUID | None = None,
    ) -> dict[str, str]:
        session = sessions.current(token(request))
        expected = Selection(
            operator_id=operator_id, site_id=site_id, entity_id=entity_id
        )
        if session.binding is None or session.binding.selection != expected:
            raise PermissionError
        key = access.read(session.identity.subject, session.binding, "site.read")
        sessions.current(token(request))
        return {"local_key": key}

    @app.post("/api/v1/rosters/preview", response_model=ScopedPreview)
    async def roster_preview(request: Request) -> ScopedPreview | JSONResponse:
        session = authenticated_post(request)
        if session.binding is None:
            raise PermissionError
        media_type = request.headers.get("content-type", "").partition(";")[0]
        if media_type.lower() != "text/csv":
            return error(415, "invalid_content_type")

        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_BYTES:
                return error(413, "file_too_large")
            content.extend(chunk)
        try:
            result = await run_in_threadpool(
                scoped_preview,
                access,
                session.identity.subject,
                session.binding,
                bytes(content),
                request.headers.get("x-roster-sha256"),
            )
        except PreviewError as exc:
            sessions.current(token(request))
            return error(422, str(exc))
        sessions.current(token(request))
        return result

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(request: Request, response: Response) -> None:
        authenticated_post(request)
        sessions.revoke(token(request))
        response.delete_cookie(cookie, secure=secure, httponly=True, samesite="lax")
        response.headers["Clear-Site-Data"] = '"cache", "storage"'

    return app
