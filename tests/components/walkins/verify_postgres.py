"""Give a walk-in one session, and join or separate the booking that arrives later."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.roster.walkins.contracts import MatchDecision, WalkInRequest, WalkIns
from app.roster.walkins.service import add_walk_in, decide_match, read_walk_ins
from app.sessions.contracts import UndeliveredRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    UnscannedStock,
    commit_roster,
    read_roster,
    record_undelivered,
)
from tools.ci.services.identity import PRIMARY, SITE, denied

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
GRANTS = """
    GRANT SELECT, INSERT ON public.walk_in, public.booking_match,
        public.match_decision TO scope_reader
"""


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    run = uuid4().hex[:6].upper()
    operator, person, entity = PRIMARY.operator_id, PRIMARY.principal_id, uuid4()
    nurse, manager = (
        Binding(
            subject=str(person), role=role,
            scope=Scope(operator, person, SITE, entity, uuid4()),
        )
        for role in ("capture", "manager")
    )  # fmt: skip
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        conn.exec_driver_sql(
            "INSERT INTO billing_entity VALUES (%s,%s,%s)",
            (operator, entity, f"walk-{run}"),
        )
        conn.exec_driver_sql(
            "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity)
        )
        for held in (nurse, manager):
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (operator, held.scope.assignment_id, person, SITE, entity, held.role),
            )
        today: date = conn.exec_driver_sql(
            "SELECT timezone(timezone, now())::date FROM site"
            " WHERE operator_id = %s AND id = %s",
            (operator, SITE),
        ).scalar_one()
    access = Access(
        runtime,
        "demo",
        (nurse, manager),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )

    def now() -> datetime:
        return datetime.now(UTC)

    def arrive(
        patient: str, by: Binding = manager, key: UUID | None = None, **more: Any
    ) -> tuple[Any, bool]:
        values = dict(
            recorded_at=now(), service_date=today, shift_code="AM",
            patient_ref=f"{run}-{patient}", booked_service="HD", payer_code="PAYER",
            reason="transferred_today",
        )  # fmt: skip
        request = WalkInRequest.model_validate(values | more)
        return add_walk_in(access, by.subject, by, key or uuid4(), request)

    def book(*patients: str, day: date = today) -> int:
        lines = "".join(
            f"{run}-{name}-{day},{SITE},{day},AM,{run}-{name},HD,PAYER\n"
            for name in patients
        )
        content = (HEADER + lines).encode()
        done = commit_roster(
            access, nurse.subject, nurse, uuid4(), content,
            sha256(content).hexdigest(), day, now(),
        )  # fmt: skip
        return done.result.waiting

    def roster() -> dict[str, str]:
        page = read_roster(access, nurse.subject, nurse, today)
        return {s.source_booking_id: s.patient_ref for s in page.sessions}

    def view() -> WalkIns:
        return read_walk_ins(access, manager.subject, manager)

    def decide(booking: UUID, verdict: str, by: Binding = manager) -> None:
        request = MatchDecision.model_validate(
            dict(decided_at=now(), verdict=verdict, reason="checked_with_patient")
        )
        decide_match(access, by.subject, by, uuid4(), booking, request)

    # One session at once, and only a manager adds it.
    with denied():
        arrive("ONE", by=nurse)
    key = uuid4()
    at = now()
    first, created = arrive("ONE", key=key, recorded_at=at)
    again, repeated = arrive("ONE", key=key, recorded_at=at)
    assert (created, repeated, again) == (True, False, first)
    assert roster() == {first.source_booking_id: f"{run}-ONE"}
    refused("already_booked", lambda: arrive("ONE"))
    refused("wrong_day", lambda: arrive("SOON", service_date=today + timedelta(1)))
    refused("wrong_day", lambda: arrive("LATE", service_date=today - timedelta(2)))
    refused("time_in_future", lambda: arrive("SOON", recorded_at=now() + timedelta(1)))
    refused("invalid_request", lambda: arrive("A\u0007B"))
    with admin.connect() as conn:
        stored: str = conn.exec_driver_sql(
            "SELECT payload::text FROM observation WHERE event_id = %s", (key,)
        ).scalar_one()
    assert f"{run}-ONE" not in stored

    # The booking of the same patient waits. Everybody else is on the roster at once.
    assert book("ONE", "TWO") == 1
    assert set(roster().values()) == {f"{run}-ONE", f"{run}-TWO"}
    assert len(roster()) == 2
    (waiting,) = view().waiting
    assert waiting.source_booking_id == f"{run}-ONE-{today}"
    assert waiting.walk_in.session_id == first.session_id
    assert (view().shifts, view().services) == (("AM",), ("HD",))
    # A repeated file changes nothing, and neither does one with more bookings.
    book("ONE", "TWO")
    book("ONE", "TWO", "THREE")
    assert len(roster()) == 3 and len(view().waiting) == 1
    # The booking of another day has nothing to do with it.
    book("ONE", day=today + timedelta(3))
    assert len(view().waiting) == 1

    # The same treatment stays one session, and its invoice finds it.
    with denied():
        decide(waiting.booking_id, "same", by=nurse)
    refused("not_found", lambda: decide(uuid4(), "same"))
    decide(waiting.booking_id, "same")
    refused("already_decided", lambda: decide(waiting.booking_id, "other"))
    assert len(roster()) == 3 and not view().waiting
    linked = {w.session_id: w.linked_booking for w in view().walk_ins}
    assert linked == {first.session_id: f"{run}-ONE-{today}"}
    assert book("ONE", "TWO", "THREE", "FOUR") == 0
    assert len(roster()) == 4 and not view().waiting
    with scoped_transaction(runtime, manager.scope) as conn:
        named = conn.execute(
            text("SELECT * FROM public.walk_in_sessions(CAST(:names AS text[]))"),
            {"names": [f"{run}-ONE-{today}", f"{run}-TWO-{today}"]},
        ).all()
    assert [tuple(row) for row in named] == [(f"{run}-ONE-{today}", first.session_id)]

    # Another treatment on the same day gets its own session.
    second, _ = arrive("FIVE")
    book("FIVE")
    (waiting,) = view().waiting
    decide(waiting.booking_id, "other")
    assert list(roster().values()).count(f"{run}-FIVE") == 2

    # A walk-in that was cancelled is no reason to wait, and cannot be the booking.
    def cancel(session: UUID) -> None:
        page = read_roster(access, nurse.subject, nurse, today).sessions
        (found,) = (s for s in page if s.session_id == session)
        record_undelivered(
            access, nurse.subject, nurse, uuid4(), found.booking_id, found.version,
            UndeliveredRequest(
                occurred_at=now(), outcome="cancelled", reason="went_home", opened=()
            ),
            UnscannedStock(),
        )  # fmt: skip

    gone, _ = arrive("SIX")
    cancel(gone.session_id)
    book("SIX")
    assert not view().waiting
    left, _ = arrive("SEVEN")
    book("SEVEN")
    (waiting,) = view().waiting
    cancel(left.session_id)
    refused("walk_in_not_delivered", lambda: decide(waiting.booking_id, "same"))
    decide(waiting.booking_id, "other")
    assert list(roster().values()).count(f"{run}-SEVEN") == 2

    # The file and the walk-in arrive together. The patient has one session either way.
    def attempt(call: Callable[[], object]) -> str:
        try:
            call()
        except Refused as error:
            return error.code
        return "done"

    for name in ("RACE-A", "RACE-B", "RACE-C"):
        calls: tuple[Callable[[], object], ...] = (
            lambda name=name: arrive(name), lambda name=name: book(name),  # type: ignore[misc]
        )  # fmt: skip
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(attempt, calls))
        assert outcomes in (["done", "done"], ["already_booked", "done"]), outcomes
        assert list(roster().values()).count(f"{run}-{name}") == 1

    # The database refuses a second session, whoever asks for it.
    pending = view().waiting
    if not pending:
        arrive("EIGHT")
        book("EIGHT")
        pending = view().waiting
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO care_session (operator_id, site_id, entity_id, booking_id,
                   patient_ref, batch_id, line, actor_id)
               SELECT operator_id, site_id, entity_id, %s, patient_ref, batch_id, line,
                   actor_id FROM care_session WHERE id = %s""",
            (pending[0].booking_id, pending[0].walk_in.session_id),
        )
    print("Verified walk-ins, bookings that arrive later and one session for each.")
