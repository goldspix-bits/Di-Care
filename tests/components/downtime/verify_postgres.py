"""Enter treatments from paper after their end, whatever the water loop says now."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.sessions.contracts import SessionView, StartRequest
from app.sessions.downtime.contracts import PaperRequest, ReviewRequest
from app.sessions.downtime.service import enter_paper, list_paper, review_paper
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster, start_session
from tools.ci.services.identity import PRIMARY, SECOND, SITE, denied

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
GRANTS = """
    GRANT SELECT, INSERT ON public.downtime_entry, public.downtime_review TO scope_reader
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
    operator, entity = PRIMARY.operator_id, uuid4()
    nurse_id, boss_id = PRIMARY.principal_id, uuid4()
    loop, station = uuid4(), uuid4()

    def binding(person: UUID, role: str) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    nurse, boss = binding(nurse_id, "capture"), binding(boss_id, "manager")
    # The same person with another role, which is no independent look.
    twin = binding(nurse_id, "manager")
    with admin.begin() as conn:
        run_sql = conn.exec_driver_sql
        run_sql(GRANTS)
        run_sql(
            "INSERT INTO principal VALUES (%s,%s,%s,%s)",
            (operator, boss_id, "demo", str(boss_id)),
        )
        run_sql(
            "INSERT INTO billing_entity VALUES (%s,%s,%s)",
            (operator, entity, f"paper-{run}"),
        )
        run_sql("INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity))
        for held in (nurse, boss, twin):
            run_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    operator, held.scope.assignment_id, held.scope.principal_id, SITE,
                    entity, held.role,
                ),
            )  # fmt: skip
        # Nothing is known about this loop, so nobody can start a session on it.
        run_sql(
            """INSERT INTO centre_loop (operator_id, site_id, entity_id, loop_id, version,
                   status) VALUES (%s,%s,%s,%s,1,'held')""",
            (operator, SITE, entity, loop),
        )
        run_sql(
            """INSERT INTO centre_station (operator_id, site_id, entity_id, station_id,
                   loop_id) VALUES (%s,%s,%s,%s,%s)""",
            (operator, SITE, entity, station, loop),
        )
    access = Access(
        runtime,
        "demo",
        (nurse, boss),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    alone = Access(
        runtime, "demo", (twin,), FixedRoles(), patients=PatientKeys(synthetic=True)
    )

    def now() -> datetime:
        return datetime.now(UTC)

    day = date(2098, 4, 1)
    content = (
        HEADER
        + "".join(f"{run}-{n},{SITE},{day},AM,P-{run}-{n},HD,PAYER\n" for n in range(4))
    ).encode()
    commit_roster(
        access, nurse.subject, nurse, uuid4(), content, sha256(content).hexdigest(),
        day, now(),
    )  # fmt: skip

    def sessions() -> tuple[SessionView, ...]:
        return read_roster(access, nurse.subject, nurse, day).sessions

    first, second, third, fourth = (s.session_id for s in sessions())
    begun = now() - timedelta(hours=5)

    def enter(
        session: UUID, paper: str, by: Binding = nurse, key: UUID | None = None,
        **more: Any,
    ) -> tuple[Any, bool]:  # fmt: skip
        values = dict(
            paper_ref=paper, station_id=station, started_at=begun,
            ended_at=begun + timedelta(hours=4), outcome="completed",
        )  # fmt: skip
        request = PaperRequest.model_validate(values | more)
        return enter_paper(access, by.subject, by, key or uuid4(), session, request)

    def compare(session: UUID, verdict: str, by: Binding = boss) -> None:
        request = ReviewRequest.model_validate(
            dict(reviewed_at=now(), verdict=verdict, reason="sheet_compared")
        )
        review_paper(
            alone if by is twin else access, by.subject, by, uuid4(), session, request
        )

    # The loop is held, so a start is refused. The past treatment can be entered.
    def begin() -> None:
        start_session(
            access, nurse.subject, nurse, uuid4(), first, 1,
            StartRequest(
                occurred_at=now(), station_id=station, loop_id=loop, loop_version=1,
                patient_confirmed=True,
            ),
        )  # fmt: skip

    refused("release_held", begin)
    refused(
        "not_ended", lambda: enter(first, "S-1", ended_at=now() + timedelta(hours=1))
    )
    refused(
        "too_long_ago", lambda: enter(first, "S-1", started_at=now() - timedelta(8))
    )
    refused("unknown_station", lambda: enter(first, "S-1", station_id=uuid4()))
    refused("not_found", lambda: enter(uuid4(), "S-1"))
    with denied():
        enter(first, "S-1", by=boss)
    key = uuid4()
    done, created = enter(first, "s-1", key=key)
    again, repeated = enter(first, "s-1", key=key)
    assert (created, repeated, again) == (True, False, done)
    view = done.session
    assert (view.state, view.version, view.station_id) == ("completed", 3, station)
    assert (view.started_at, view.ended_at) == (begun, begun + timedelta(hours=4))
    assert view.disposition.review_reasons == ("missing_scan", "missing_rate")
    refused("already_begun", lambda: enter(first, "S-9"))
    refused("paper_entered", lambda: enter(second, "S-1"))
    short, _ = enter(second, "S-2", outcome="shortened", reason="felt_unwell")
    assert (short.session.state, short.session.reason) == ("shortened", "felt_unwell")

    # Another person compares it with the sheet, once.
    with denied():
        compare(first, "confirmed", by=nurse)
    refused("not_independent", lambda: compare(first, "confirmed", by=twin))
    refused("not_found", lambda: compare(third, "confirmed"))
    compare(first, "confirmed")
    refused("already_reviewed", lambda: compare(first, "disputed"))
    compare(second, "disputed")
    enter(third, "S-3")
    listed = list_paper(access, boss.subject, boss).entries
    assert [(e.paper_ref, e.verdict) for e in listed] == [
        ("S-3", None), ("S-2", "disputed"), ("S-1", "confirmed"),
    ]  # fmt: skip

    # An entry alone can never leave a session open, or free the way for a start.
    values = (
        operator, SITE, entity, fourth, key, "S-4", station, begun,
        begun + timedelta(hours=1), nurse_id,
    )  # fmt: skip
    insert = """INSERT INTO downtime_entry (operator_id, site_id, entity_id, session_id,
        event_id, paper_ref, station_id, started_at, ended_at, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(insert, values)
    with denied("23514"), admin.begin() as conn:
        conn.exec_driver_sql(insert, values)
        conn.exec_driver_sql(
            """UPDATE care_session SET state = 'started', version = 2, station_id = %s,
                   loop_version = 1 WHERE id = %s""",
            (station, fourth),
        )
    outsider = Binding(
        subject=str(SECOND.principal_id), role="manager",
        scope=Scope(operator, SECOND.principal_id, SITE, entity, uuid4()),
    )  # fmt: skip
    with denied():
        list_paper(access, outsider.subject, outsider)
    print(
        "Verified treatments from paper, their independent look and no way to a start."
    )
