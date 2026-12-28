"""Optional read-only identity surface, served under the application's origin."""

import logging
import time
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from app.assist.bot.routes import bot_router
from app.assist.briefing.routes import briefing_router
from app.assist.camera.routes import camera_router
from app.assist.gemini import Gemini
from app.assist.photos.routes import photo_router
from app.assist.questions.routes import question_router
from app.audit.routes import audit_router
from app.centre.handover.routes import handover_router
from app.centre.outages.routes import outage_router
from app.centre.outages.service import faulty
from app.centre.readings.routes import reading_router
from app.centre.writer.routes import loop_router
from app.centre.writer.service import blocks
from app.events import reads
from app.finance.comparison.routes import comparison_router
from app.finance.expenses.routes import expense_router
from app.finance.rates.routes import rate_router
from app.finance.receipts.routes import receipt_router
from app.finance.rehearsal.routes import exercise_router
from app.finance.scheme.routes import scheme_router
from app.followup.routes import followup_router
from app.hardware.routes import hardware_router
from app.identity.access import (
    Access,
    Authorizer,
    Binding,
    FixedRoles,
    PolicyUnavailable,
    Selection,
)
from app.identity.errors import cause, error
from app.identity.oidc import Challenge, Identity, InvalidLogin, Provider, Settings
from app.identity.proof import Evidence, issue_proof
from app.identity.relationships import RelationshipPolicy
from app.identity.scope import Scope, scoped_transaction
from app.identity.seats import SHIFT, Seats, too_simple
from app.identity.sessions import Session, Sessions, StepUpRequest
from app.monthly.routes import monthly_router
from app.names.routes import name_router
from app.network.routes import network_router
from app.patients.keys import PatientKeys
from app.people.routes import people_router
from app.places.contracts import NamedPlace
from app.places.routes import place_router
from app.places.service import named_places
from app.reporting.digest.routes import digest_router
from app.reporting.metrics.routes import metric_router
from app.reporting.summary.routes import summary_router
from app.roster.preview import PreviewError
from app.roster.service import ScopedPreview, scoped_preview
from app.roster.walkins.routes import walk_ins_router
from app.sessions.downtime.routes import downtime_router
from app.sessions.lifecycle import Refused
from app.sessions.routes import (
    TooLarge,
    is_csv,
    read_body,
    refused,
    session_router,
)
from app.stock.availability.routes import availability_router
from app.stock.conflicts.routes import conflict_router
from app.stock.counts.routes import count_router
from app.stock.decisions.routes import decision_router
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.routes import issue_router
from app.stock.opening.routes import opening_router
from app.stock.planning.routes import planning_router
from app.stock.receiving.routes import receiving_router
from app.stock.reuse.routes import reuse_router
from app.stock.shipments.routes import shipments_router
from app.stock.warehouse.routes import warehouse_router
from app.sync.routes import sync_router
from app.usage.policy import load as load_usage
from app.usage.routes import usage_router

# Shown to the signed-in person. The authorizer decides again on every request.
PROFILE_ACTIONS = (
    "site.read",
    "station.read",
    "roster.preview",
    "roster.commit",
    "roster.read",
    "roster.walk_in",
    "downtime.read",
    "downtime.review",
    "hardware.read",
    "hardware.register",
    "hardware.report",
    "hardware.supply",
    "session.read",
    "session.start",
    "session.terminate",
    "session.close_undelivered",
    "session.record_use",
    "stock.read",
    "stock.count",
    "stock.discard",
    "reuse.read",
    "reuse.request",
    "reuse.decide",
    "reuse.test",
    "stock.hold",
    "stock.reserve",
    "stock.transfer",
    "access.read",
    "access.request",
    "access.decide",
    "access.end",
    "place.read",
    "place.change",
    "place.request",
    "audit.search",
    "network.read",
    "monthly.read",
    "monthly.record",
    "stock.item.add",
    "stock.opening.read",
    "stock.opening.sign",
    "stock.receipt.read",
    "stock.receive",
    "variance.read",
    "loop.hold",
    "loop.contact",
    "loop.read",
    "loop.release",
    "reading.record",
    "fault.open",
    "fault.read",
    "fault.return",
    "handover.read",
    "handover.record",
    "handover.close",
    "handover.close_clinical",
    "followup.read",
    "followup.record",
    "followup.resolve",
    "device.sync",
    "device.enrol",
    "device.revoke",
    "sync.read",
    "stock.adjustment.read",
    "stock.adjustment.request",
    "stock.adjustment.decide",
    "finance.invoice.import",
    "finance.compare",
    "finance.review.read",
    "finance.expense.read",
    "finance.expense.request",
    "finance.expense.decide",
    "finance.rate.read",
    "finance.rate.request",
    "finance.rate.decide",
    "finance.rehearse",
    "finance.scheme.read",
    "finance.scheme.import",
    "assist.photo.read",
    "assist.bot.receive",
    "assist.phone.manage",
    "assist.briefing.decide",
    "assist.ask",
    "assist.camera.read",
    "assist.camera.send",
    "metrics.run",
    "metrics.read",
    "summary.read",
    "digest.read",
    "digest.make",
)

LOG = logging.getLogger("uvicorn.error")


Code = Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class UnlockCode(BaseModel):
    """A short code for this person on this tablet."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    device_id: UUID
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
    ]
    code: Code


class Unlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    person: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{16}$")]
    code: Code


class StepUpAsk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Keep equal to access.PRIVILEGED.
    action: Literal[
        "loop.release",
        "stock.adjustment.decide",
        "finance.expense.decide",
        "finance.rate.decide",
        "access.decide",
        "reuse.decide",
        "stock.opening.sign",
    ]
    object_ref: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_-]{0,199}$")]


def create_identity_app(
    settings: Settings,
    engine: Engine,
    policy: Authorizer | None = None,
    patients: PatientKeys | None = None,
    synthetic: bool = False,
) -> FastAPI:
    synthetic = synthetic or settings.local_demo
    app = FastAPI(
        title="Di-Care identity",
        openapi_url="/api/v1/identity/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    if policy is None and settings.relationships is not None:
        policy = RelationshipPolicy(settings.relationships)
    elif policy is None:
        policy = FixedRoles()
    model = policy.model if isinstance(policy, RelationshipPolicy) else None
    access = Access(
        engine,
        settings.issuer,
        settings.bindings,
        policy,
        model,
        from_database=settings.assignments == "database",
        # Only the isolated demonstration may store something without a key.
        patients=(patients or PatientKeys()).model_copy(
            update={"synthetic": settings.local_demo}
        ),
    )
    provider = Provider(settings)
    sessions = Sessions()
    secure = not settings.local_demo
    cookie = "__Host-di-care" if secure else "di-care-demo"
    seats = Seats()
    seat_cookie = cookie + "-seat"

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
        # Not "storage": a tablet keeps its encrypted, unsent entries there.
        response.headers["Clear-Site-Data"] = '"cache"'

    def require_origin(request: Request) -> None:
        if request.headers.get("origin") != settings.origin:
            raise PermissionError

    def authenticated_post(request: Request) -> Session:
        require_origin(request)
        session = sessions.current(token(request))
        if request.headers.get("x-csrf-token") != session.csrf:
            raise PermissionError
        return session

    def shown(request: Request) -> Session:
        """The session, unless the page that asks shows an earlier one.

        All tabs of a browser share one session. A tab that names what it shows never
        gets the data of another person or place under its old heading.
        """
        session = sessions.current(token(request))
        view = request.headers.get("x-session-view")
        if view is not None and view != session.csrf:
            raise Refused(409, "session_changed")
        return session

    def selected(session: Session) -> tuple[str, Binding]:
        if session.binding is None:
            raise PermissionError
        return session.identity.subject, session.binding

    app.add_exception_handler(Refused, refused)

    def reader(request: Request) -> tuple[str, Binding]:
        found = selected(shown(request))
        # Whoever reads through this is recorded below.
        request.state.reader = found[1]
        return found

    def writer(request: Request) -> tuple[str, Binding]:
        return selected(authenticated_post(request))

    app.include_router(
        session_router(access, reader, writer, LedgerStock(), blocks, faulty)
    )
    app.include_router(loop_router(access, writer))
    app.include_router(reading_router(access, reader, writer))
    app.include_router(outage_router(access, reader, writer))
    app.include_router(availability_router(access, reader, writer))
    app.include_router(receiving_router(access, reader, writer))
    app.include_router(opening_router(access, reader, writer))
    app.include_router(warehouse_router(access, reader, writer))
    app.include_router(shipments_router(access, reader, writer))
    app.include_router(planning_router(access, reader))
    app.include_router(walk_ins_router(access, reader, writer))
    app.include_router(downtime_router(access, reader, writer))
    app.include_router(hardware_router(access, reader, writer))
    app.include_router(audit_router(access, reader))
    app.include_router(people_router(access, reader, writer))
    app.include_router(place_router(access, reader, writer))
    app.include_router(usage_router(access, reader, writer, load_usage()))
    app.include_router(conflict_router(access, reader, writer))
    app.include_router(handover_router(access, reader, writer))
    app.include_router(followup_router(access, reader, writer))
    app.include_router(sync_router(access, reader, writer))
    app.include_router(decision_router(access, reader, writer))
    app.include_router(issue_router(access, reader, writer))
    app.include_router(reuse_router(access, reader, writer))
    app.include_router(count_router(access, reader, writer, settings.variance))
    app.include_router(metric_router(access, reader, writer))
    app.include_router(name_router(access, reader))
    app.include_router(network_router(access, reader, settings.head_office))
    app.include_router(monthly_router(access, reader, writer))
    app.include_router(summary_router(access, reader, synthetic))
    app.include_router(digest_router(access, reader, writer, synthetic))
    app.include_router(comparison_router(access, reader, writer, settings.billing))
    app.include_router(expense_router(access, reader, writer, settings.expenses))
    app.include_router(rate_router(access, reader, writer, settings.billing))
    app.include_router(receipt_router(access, reader, writer))
    app.include_router(exercise_router(access, writer))
    made_up = Gemini(settings.free_gemini) if settings.free_gemini else None
    app.include_router(photo_router(access, reader, writer, settings.assist, made_up))
    app.include_router(bot_router(access, reader, writer, settings.assist, made_up))
    app.include_router(
        briefing_router(access, reader, writer, settings.assist, made_up)
    )
    app.include_router(question_router(access, writer, settings.assist))
    app.include_router(
        camera_router(access, reader, writer, settings.assist, settings.cameras)
    )
    app.include_router(scheme_router(access, reader, writer, settings.scheme))

    @app.exception_handler(RequestValidationError)
    async def malformed(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error(422, "invalid_request")

    async def record_reads(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """Save the audit row first. Without it, `protect` answers with an error.

        This is no middleware of its own. A second layer drops a command whose sender
        hangs up right after sending it.
        """

        async def save(decision: reads.Decision) -> None:
            binding = getattr(request.state, "reader", None)
            if binding is None:
                return
            route = request.scope["route"]
            await run_in_threadpool(
                reads.record,
                engine,
                binding,
                route.operation_id or route.name,
                reads.identifiers(route.dependant.path_params, request.path_params),
                decision,
            )

        try:
            response = await call_next(request)
        except PermissionError:
            await save("denied")
            raise
        decision = reads.judge(response.status_code)
        if decision is not None:
            await save(decision)
        return response

    @app.middleware("http")
    async def protect(request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            response = await record_reads(request, call_next)
        except InvalidLogin:
            response = error(401, "login_required")
        except PermissionError:
            response = error(403, "forbidden")
        except (
            PolicyUnavailable,
            SQLAlchemyError,
            httpx.HTTPError,
            ValueError,
        ) as exc:
            LOG.error("%s could not be answered: %s", request.method, cause(exc))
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

    @app.post("/api/v1/auth/step-up")
    def step_up(request: Request, ask: StepUpAsk) -> dict[str, str]:
        """Start a second-factor login for one action. The session stays as it is."""
        session = authenticated_post(request)
        subject, binding = selected(session)
        if settings.step_up is None:
            raise Refused(403, "step_up_unavailable")
        access.read(subject, binding, ask.action)
        challenge = Challenge()
        location = provider.begin(challenge, settings.step_up.acr)
        sessions.step_up(
            token(request),
            StepUpRequest(challenge, session, ask.action, ask.object_ref),
        )
        return {"location": location}

    def approve(request: Request, started: StepUpRequest, code: str) -> dict[str, str]:
        identity = provider.finish(started.challenge, code)
        # The person may have switched or locked while the provider answered.
        session = sessions.current(token(request))
        if session is not started.session or settings.step_up is None:
            raise InvalidLogin
        subject, binding = selected(session)
        at = identity.authenticated_at
        if (
            identity.subject != subject
            or identity.acr != settings.step_up.acr
            or at is None
            # The provider's clock may be a little behind.
            or at < started.challenge.started - 30
        ):
            raise Refused(403, "step_up_required")
        access.read(subject, binding, started.action)
        evidence = Evidence(identity.acr, datetime.fromtimestamp(at, UTC))
        with scoped_transaction(engine, binding.scope) as conn:
            proof = issue_proof(
                conn, binding.scope, started.action, started.object_ref, evidence
            )
            # Everything above may have waited. A session that ended gets no proof.
            if sessions.current(token(request)) is not session:
                raise InvalidLogin
        if sessions.current(token(request)) is not session:
            raise InvalidLogin
        expires = proof.expires_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        return {"proof_id": str(proof.proof_id), "expires_at": expires}

    @app.get("/callback")
    def callback(
        request: Request, response: Response, code: str, state: str
    ) -> dict[str, str]:
        started = sessions.consume(token(request), state)
        if isinstance(started, StepUpRequest):
            return approve(request, started, code)
        identity = provider.finish(started, code)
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

    @app.get("/api/v1/me/places")
    def places(request: Request) -> tuple[NamedPlace, ...]:
        """The names of the contexts. Without them, a person can still choose by ID."""
        session = sessions.current(token(request))
        subject = session.identity.subject
        found = named_places(access, subject, access.contexts(subject))
        sessions.current(token(request))
        return found

    @app.get("/api/v1/me")
    def profile(request: Request) -> dict[str, object]:
        session = shown(request)
        choices = access.contexts(session.identity.subject)
        binding = session.binding
        if binding is not None and binding.selection not in choices:
            raise PermissionError
        actions = {}
        if binding is not None:
            for action in PROFILE_ACTIONS:
                try:
                    access.read(session.identity.subject, binding, action)
                    actions[action] = True
                except PermissionError:
                    actions[action] = False
        sessions.current(token(request))
        return {
            "account_id": session.identity.subject,
            # What an owner of a task is named by. The account is the provider's name.
            "person_id": str(binding.scope.principal_id) if binding else None,
            "name": seats.name_of(seat(request), session.identity.subject),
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
        for binding in access.held(subject):
            if binding.selection == selection:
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
        session = shown(request)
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
        if not is_csv(request):
            return error(415, "invalid_content_type")
        try:
            content = await read_body(request)
        except TooLarge:
            return error(413, "file_too_large")
        try:
            result = await run_in_threadpool(
                scoped_preview,
                access,
                session.identity.subject,
                session.binding,
                content,
                request.headers.get("x-roster-sha256"),
            )
        except PreviewError as exc:
            sessions.current(token(request))
            return error(422, str(exc))
        sessions.current(token(request))
        return result

    def seat(request: Request) -> str:
        return request.cookies.get(seat_cookie, "")

    def require_tablet(scope: Scope, device_id: UUID) -> None:
        """Only a tablet that a manager set up here, and has not stopped since."""
        with scoped_transaction(engine, scope) as conn:
            if not conn.scalar(
                text("""SELECT EXISTS (SELECT FROM public.sync_device
                    WHERE device_id = :device AND revoked_at IS NULL)"""),
                {"device": device_id},
            ):
                raise Refused(409, "not_a_tablet")

    @app.get("/api/v1/auth/unlock")
    def unlockers(request: Request) -> list[dict[str, str]]:
        """Who can unlock this browser. Only the names that they chose for it."""
        return [
            {"id": person, "name": name}
            for person, name in seats.people(seat(request)).items()
        ]

    @app.post("/api/v1/auth/unlock-code", status_code=204)
    def set_code(request: Request, response: Response, ask: UnlockCode) -> None:
        session = authenticated_post(request)
        subject, binding = selected(session)
        access.read(subject, binding, "device.sync")
        require_tablet(binding.scope, ask.device_id)
        if too_simple(ask.code):
            raise Refused(422, "code_too_simple", ("code",))
        found = seats.add(
            seat(request), ask.device_id, session.identity, binding.selection,
            binding.scope, ask.name, ask.code,
        )  # fmt: skip
        response.set_cookie(
            seat_cookie, found, max_age=SHIFT, secure=secure, httponly=True,
            samesite="strict",
        )  # fmt: skip

    @app.post("/api/v1/auth/unlock")
    def unlock(request: Request, response: Response, ask: Unlock) -> dict[str, object]:
        """Open a session again. It gives no more than the full login gave."""
        require_origin(request)
        member, device_id = seats.open(seat(request), ask.person, ask.code)
        subject = member.identity.subject
        try:
            require_tablet(member.scope, device_id)
        except Refused:
            seats.close(seat(request))
            raise InvalidLogin from None
        # The access may have ended or changed since the code was set.
        for binding in access.held(subject):
            if binding.selection == member.selection:
                access.read(subject, binding, "context.select")
                identity = Identity(
                    subject,
                    min(time.time() + 900, member.until),
                    signed_in=member.identity.signed_in,
                )
                session = Session(identity, binding)
                set_cookie(response, session, sessions.unlock(session, token(request)))
                return {"csrf": session.csrf, "context": binding.selection}
        seats.forget(seat(request), subject)
        raise PermissionError

    @app.post("/api/v1/auth/unlock-code/forget", status_code=204)
    def forget_code(request: Request) -> None:
        session = authenticated_post(request)
        seats.forget(seat(request), session.identity.subject)

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(request: Request, response: Response) -> None:
        authenticated_post(request)
        sessions.revoke(token(request))
        response.delete_cookie(cookie, secure=secure, httponly=True, samesite="lax")
        response.headers["Clear-Site-Data"] = '"cache"'

    return app
