"""Enter a treatment from its paper sheet, and let somebody else compare the two."""

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.centre.guard.service import Start
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.downtime.contracts import (
    PaperEntry,
    PaperList,
    PaperRequest,
    PaperResult,
    ReviewRequest,
    ReviewResult,
)
from app.sessions.lifecycle import Refused, State, require_time
from app.sessions.service import (
    add_disposition,
    advance,
    load_session,
    run_command,
    to_receipt,
)

SHOWN = 200
_REFUSED = {
    "DC134": (422, "not_ended", ("ended_at",)),
    "DC135": (422, "too_long_ago", ("started_at",)),
    "DC136": (403, "not_independent", ()),
}
_SESSION = text(
    "SELECT state, version FROM public.care_session WHERE id = :session FOR UPDATE"
)
_STATION = text("""
    SELECT s.loop_id, l.version FROM public.centre_station s
    JOIN public.centre_loop l USING (operator_id, site_id, entity_key, loop_id)
    WHERE s.station_id = :station
""")
_ADD = text("""
    INSERT INTO public.downtime_entry
        (operator_id, site_id, entity_id, session_id, event_id, paper_ref, station_id,
         started_at, ended_at, actor_id)
    VALUES (:operator, :site, :entity, :session, :event, :paper, :station, :started,
            :ended, :actor)
""")
_REVIEW = text("""
    INSERT INTO public.downtime_review
        (operator_id, site_id, entity_id, session_id, event_id, verdict, reason, actor_id)
    VALUES (:operator, :site, :entity, :session, :event, :verdict, :reason, :actor)
""")
_LIST = text("""
    SELECT d.session_id, r.payload->>'source_booking_id' AS source_booking_id,
           CAST(r.payload->>'service_date' AS date) AS service_date,
           r.payload->>'shift_code' AS shift_code, d.paper_ref, d.station_id,
           d.started_at, d.ended_at, s.state, d.created_at AS entered_at,
           d.actor_id AS entered_by, v.verdict, v.reason
    FROM public.downtime_entry d
    JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
        = (d.operator_id, d.site_id, d.entity_key, d.session_id)
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
        = (s.operator_id, s.batch_id, s.line)
    LEFT JOIN public.downtime_review v
        ON (v.operator_id, v.site_id, v.entity_key, v.session_id)
        = (d.operator_id, d.site_id, d.entity_key, d.session_id)
    WHERE v.verdict IS DISTINCT FROM 'confirmed'
       OR d.created_at > now() - interval '30 days'
    ORDER BY v.verdict IS NOT NULL, coalesce(v.verdict = 'confirmed', false),
             d.created_at, d.session_id
    LIMIT :shown
""")


def _save(conn: Connection, statement: Any, values: dict[str, Any], again: str) -> None:
    try:
        conn.execute(statement, values)
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None) or ""
        if code == "23505":
            raise Refused(409, again) from exc
        if code in _REFUSED:
            raise Refused(*_REFUSED[code]) from exc
        raise


def _base(binding: Binding, key: UUID, session_id: UUID) -> dict[str, Any]:
    scope = binding.scope
    return dict(
        operator=scope.operator_id, site=scope.site_id, entity=scope.entity_id,
        actor=scope.principal_id, event=key, session=session_id,
    )  # fmt: skip


def enter_paper(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    request: PaperRequest,
) -> tuple[PaperResult, bool]:
    # It records a start and an end, so it needs the right to both.
    access.read(subject, binding, "session.start")
    access.read(subject, binding, "session.terminate")
    scope = binding.scope

    def write(conn: Connection) -> None:
        session = conn.execute(_SESSION, {"session": session_id}).one_or_none()
        if session is None:
            raise Refused(404, "not_found")
        if session.state != "draft":
            raise Refused(409, "already_begun")
        station = conn.execute(_STATION, {"station": request.station_id}).one_or_none()
        if station is None:
            raise Refused(422, "unknown_station", ("station_id",))
        _save(
            conn, _ADD,
            dict(
                **_base(binding, key, session_id), paper=request.paper_ref,
                station=request.station_id, started=request.started_at,
                ended=request.ended_at,
            ),
            "paper_entered",
        )  # fmt: skip
        advance(
            conn, scope, session_id, session.version, key, State.STARTED,
            request.started_at,
            station=Start(request.station_id, station.loop_id, station.version),
            observed_at=request.started_at,
        )  # fmt: skip
        advance(
            conn, scope, session_id, session.version + 1, key, State(request.outcome),
            request.ended_at, request.reason,
        )  # fmt: skip
        add_disposition(conn, scope, session_id, None)

    receipt, created = run_command(
        access, subject, binding, key, "session.entered_from_paper", request.ended_at,
        {"session_id": str(session_id), **request.model_dump(mode="json")}, write,
    )  # fmt: skip
    with scoped_transaction(access.engine, scope) as conn:
        session = load_session(conn, session_id, access.patients)
    return PaperResult(receipt=to_receipt(receipt), session=session), created


def review_paper(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    request: ReviewRequest,
) -> tuple[ReviewResult, bool]:
    access.read(subject, binding, "downtime.review")

    def write(conn: Connection) -> None:
        found = conn.execute(
            text("""SELECT clock_timestamp() AS now FROM public.downtime_entry
                WHERE session_id = :session"""),
            {"session": session_id},
        ).one_or_none()
        if found is None:
            raise Refused(404, "not_found")
        require_time(request.reviewed_at, found.now, None)
        values = dict(verdict=request.verdict, reason=request.reason)
        _save(
            conn, _REVIEW, _base(binding, key, session_id) | values, "already_reviewed"
        )

    receipt, created = run_command(
        access, subject, binding, key, "session.paper_reviewed", request.reviewed_at,
        {"session_id": str(session_id), "verdict": request.verdict, "reason": request.reason},
        write,
    )  # fmt: skip
    return ReviewResult(receipt=to_receipt(receipt)), created


def list_paper(access: Access, subject: str, binding: Binding) -> PaperList:
    access.read(subject, binding, "downtime.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(_LIST, {"shown": SHOWN}).mappings().all()
    return PaperList(entries=tuple(PaperEntry(**row) for row in rows))
