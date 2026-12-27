"""Follow one missed and one shortened session until the care team is done."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.centre.handover.contracts import (
    CheckRequest,
    CloseTaskRequest,
    StaffCount,
    TaskRequest,
)
from app.centre.handover.service import close_task, read_shift, record_check
from app.followup.contracts import (
    AffectedSession,
    FollowUp,
    IncidentRequest,
    PlanRequest,
    Proposal,
    ResolveRequest,
)
from app.followup.service import (
    open_incident,
    plan_follow_up,
    read_follow_ups,
    read_history,
    read_incident,
    resolve_follow_up,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.sessions.contracts import FinishRequest, StartRequest, UndeliveredRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    UnscannedStock,
    commit_roster,
    finish_session,
    read_roster,
    record_undelivered,
    start_session,
)
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY, REGION

# A site of its own, because the lists show everything that is open there.
PLACE = UUID(int=140_900)
OPERATOR = PRIMARY.operator_id
NURSE = Scope(OPERATOR, AVERY, PLACE, None, UUID(int=140_901))
LEAD = Scope(OPERATOR, BLAIR, PLACE, None, UUID(int=140_902))
LOOP, STATION = UUID(int=140_001), UUID(int=140_002)
DAY, LATER = date(2026, 10, 19), date(2026, 10, 21)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def denied(call: Callable[[], object]) -> None:
    try:
        call()
    except PermissionError:
        return
    raise AssertionError("Expected denial")


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.incident, public.incident_booking,
                public.follow_up TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.holds_relation(text) TO scope_reader;
            GRANT SELECT, INSERT ON public.shift_check TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (closed_event_id, outcome)
                ON public.handover_task TO scope_reader
        """)
        run(
            "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
            (OPERATOR, PLACE, REGION, str(PLACE)),
        )
        for scope, role in ((NURSE, "capture"), (LEAD, "manager")):
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, scope.assignment_id, scope.principal_id, PLACE, role),
            )
        run(
            """INSERT INTO centre_loop (operator_id,site_id,loop_id,version,status,
               policy_id,released_at,release_until,confirmed_version,confirmed_at,
               confirmed_until) VALUES (%s,%s,%s,1,'released',%s,now(),
               now()+interval '1 hour',1,now(),now()+interval '1 hour')""",
            (OPERATOR, PLACE, LOOP, uuid4()),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s)""",
            (OPERATOR, PLACE, STATION, LOOP),
        )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    nurse = Binding(subject=str(AVERY), role="capture", scope=NURSE)
    lead = Binding(subject=str(BLAIR), role="manager", scope=LEAD)
    access = Access(
        runtime,
        "demo",
        (nurse, lead),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    care, manage = (access, nurse.subject, nurse), (access, lead.subject, lead)

    def now() -> datetime:
        return datetime.now(UTC)

    due = now() + timedelta(hours=20)

    bookings: dict[UUID, UUID] = {}

    def roster(day: date, *patients: str) -> dict[str, UUID]:
        content = (
            HEADER
            + "".join(f"{day}-{p},{PLACE},{day},AM,{p},HD,PAYER\n" for p in patients)
        ).encode()
        commit_roster(*care, uuid4(), content, sha256(content).hexdigest(), day, now())
        found = read_roster(*care, day).sessions
        bookings.update({s.session_id: s.booking_id for s in found})
        return {s.patient_ref: s.session_id for s in found}

    def start(session: UUID) -> None:
        begin = StartRequest(
            occurred_at=now(), station_id=STATION, loop_id=LOOP, loop_version=1,
            patient_confirmed=True,
        )  # fmt: skip
        start_session(*care, uuid4(), session, 1, begin)

    def end(session: UUID, outcome: str) -> None:
        body = FinishRequest.model_validate(
            dict(occurred_at=now(), outcome=outcome, reason="low_pressure")
        )
        finish_session(*care, uuid4(), session, 2, body, UnscannedStock())

    def lose(session: UUID, outcome: str = "missed") -> None:
        body = UndeliveredRequest.model_validate(
            dict(occurred_at=now(), outcome=outcome, reason="loop_down")
        )
        record_undelivered(*care, uuid4(), bookings[session], 1, body, UnscannedStock())

    today = roster(DAY, "MISS", "SHORT", "DONE", "CALLED", "WAIT")
    lose(today["MISS"])
    lose(today["CALLED"], "cancelled")
    for name, outcome in (("SHORT", "shortened"), ("DONE", "completed")):
        start(today[name])
        end(today[name], outcome)

    def affected(name: str, owner: UUID = AVERY) -> AffectedSession:
        return AffectedSession(
            session_id=today[name], owner_id=owner, due_at=due, action="rebook"
        )

    def incident(
        *sessions: AffectedSession, task: UUID | None = None, key: UUID | None = None
    ) -> dict[UUID, FollowUp]:
        body = IncidentRequest(
            opened_at=now(), reason="loop_down", task_id=task, sessions=sessions
        )
        done = open_incident(*manage, key or uuid4(), body)
        return {f.session.session_id: f for f in done.result.incident.follow_ups}

    def plan(
        target: UUID,
        seen: int,
        on: date | None = None,
        session: UUID | None = None,
        owner: UUID = AVERY,
        until: datetime = due,
    ) -> FollowUp:
        body = PlanRequest(
            planned_at=now(), previous_revision=seen, owner_id=owner, due_at=until,
            action="rebook",
            proposal=Proposal(service_date=on, session_id=session) if on else None,
        )  # fmt: skip
        return plan_follow_up(*manage, uuid4(), target, body).result.follow_up

    def resolve(
        target: UUID,
        seen: int,
        how: str = "done",
        session: UUID | None = None,
        by: tuple[Access, str, Binding] = care,
    ) -> FollowUp:
        body = ResolveRequest.model_validate(
            dict(
                resolved_at=now(), previous_revision=seen, resolution=how,
                reason="seen_by_doctor", replacement_session_id=session,
            )
        )  # fmt: skip
        return resolve_follow_up(*by, uuid4(), target, body).result.follow_up

    # Three sessions did not go as booked, and nobody follows them yet.
    seen = read_follow_ups(*manage)
    assert seen.follow_ups == ()
    assert {s.session_id: s.state for s in seen.unassigned} == {
        today["MISS"]: "missed",
        today["SHORT"]: "shortened",
        today["CALLED"]: "cancelled",
    }

    # The manager hands the shift over. The clinical task stays open.
    gaps = read_shift(*manage, DAY, "AM", None).gaps
    check = CheckRequest(
        checked_at=now(), previous_revision=0, staff=StaffCount(present=1, needed=1),
        tasks=(
            *(
                TaskRequest(kind="gap", reason=g, owner_id=BLAIR, due_at=due)
                for g in gaps if g != "staff_unknown"
            ),
            TaskRequest(kind="clinical", reason="patients_missed", owner_id=AVERY, due_at=due),
        ),
    )  # fmt: skip
    shift = record_check(*manage, uuid4(), DAY, "AM", check).result.shift
    (task,) = [t.task_id for t in shift.tasks if t.kind == "clinical"]

    refused("not_found", lambda: incident(affected("MISS"), task=uuid4()))
    refused("nothing_to_follow", lambda: incident(affected("DONE")))
    refused("unknown_owner", lambda: incident(affected("MISS", uuid4())))
    late = affected("MISS").model_copy(update={"due_at": now() - timedelta(minutes=1)})
    refused("due_in_past", lambda: incident(late))
    lost = affected("MISS").model_copy(update={"session_id": uuid4()})
    # One wrong session, and nothing of the incident is kept.
    refused("not_found", lambda: incident(affected("SHORT"), lost))
    assert len(read_follow_ups(*manage).unassigned) == 3

    key = uuid4()
    opened = incident(affected("MISS"), affected("SHORT"), task=task, key=key)
    missed, short = (opened[today[n]] for n in ("MISS", "SHORT"))
    assert (missed.state, missed.revision, missed.owner_id) == ("open", 1, AVERY)
    assert missed.session.source_booking_id == f"{DAY}-MISS"
    refused("already_followed", lambda: incident(affected("MISS")))
    seen = read_follow_ups(*manage)
    assert len(seen.follow_ups) == 2
    assert [s.session_id for s in seen.unassigned] == [today["CALLED"]]

    # The handover is signed, and the manager still cannot end the clinical work.
    ending = CloseTaskRequest(closed_at=now(), outcome="done")
    refused("clinical_only", lambda: close_task(*manage, uuid4(), task, ending))
    denied(lambda: resolve(missed.follow_up_id, 1, by=manage))
    assert len(read_follow_ups(*manage).follow_ups) == 2

    # A date alone is a proposal. So is a booking, until the care team confirms it.
    proposed = plan(missed.follow_up_id, 1, on=LATER)
    assert (proposed.state, proposed.revision) == ("proposed", 2)
    refused("stale_revision", lambda: plan(missed.follow_up_id, 1, on=LATER))
    refused("unknown_owner", lambda: plan(missed.follow_up_id, 2, owner=uuid4()))
    refused("due_in_past", lambda: plan(missed.follow_up_id, 2, until=now()))
    refused("not_found", lambda: plan(uuid4(), 1))
    later = roster(LATER, "MISS", "OTHER", "SHORT")
    new = later["MISS"]
    for wrong in (later["OTHER"], today["MISS"], uuid4()):
        refused(
            "wrong_replacement",
            partial(plan, missed.follow_up_id, 2, on=LATER, session=wrong),
        )
    refused(
        "wrong_replacement",
        lambda: plan(missed.follow_up_id, 2, on=DAY, session=new),
    )
    proposed = plan(missed.follow_up_id, 2, on=LATER, session=new)
    assert proposed.replacement and proposed.replacement.session_id == new
    assert len(read_follow_ups(*care).follow_ups) == 2
    refused("wrong_replacement", lambda: resolve(missed.follow_up_id, 3, "rebooked"))
    refused(
        "wrong_replacement",
        lambda: resolve(missed.follow_up_id, 3, "rebooked", later["OTHER"]),
    )

    def race(_: int) -> str:
        try:
            resolve(missed.follow_up_id, 3, "rebooked", new)
        except Refused as error:
            return error.code
        return "won"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(race, range(4))) == ["already_resolved"] * 3 + ["won"]
    refused("already_resolved", lambda: plan(missed.follow_up_id, 4))
    refused("already_resolved", lambda: resolve(missed.follow_up_id, 4))

    # The incident still names the original booking, and keeps every step.
    kept = read_incident(*care, key)
    (row,) = [f for f in kept.follow_ups if f.follow_up_id == missed.follow_up_id]
    assert (row.session.session_id, row.session.state) == (today["MISS"], "missed")
    assert (row.state, row.decided_by) == ("rebooked", AVERY)
    assert row.replacement and row.replacement.source_booking_id == f"{LATER}-MISS"
    assert [(h.revision, h.state) for h in row.history] == [
        (1, "open"),
        (2, "proposed"),
        (3, "proposed"),
        (4, "rebooked"),
    ]
    assert kept.task_id == task
    refused("not_found", lambda: read_incident(*care, uuid4()))

    # A lost replacement is a new event with its own follow-up. A booking that is
    # already lost, or already replaces another one, replaces nothing.
    lose(later["SHORT"])
    refused(
        "wrong_replacement",
        lambda: resolve(short.follow_up_id, 1, "rebooked", later["SHORT"]),
    )
    lose(new)
    assert new in {s.session_id for s in read_follow_ups(*care).unassigned}
    assert resolve(short.follow_up_id, 1, "not_needed").state == "not_needed"
    assert read_follow_ups(*manage).follow_ups == ()

    # A session that waits can be followed as well, and again after it was resolved.
    waiting = incident(affected("WAIT"))[today["WAIT"]]
    refused(
        "wrong_replacement",
        lambda: resolve(waiting.follow_up_id, 1, "done", new),
    )
    # Neither the original itself nor an earlier session replaces it.
    before = roster(DAY - timedelta(days=2), "WAIT")["WAIT"]
    for wrong in (today["WAIT"], before):
        refused(
            "wrong_replacement",
            partial(resolve, waiting.follow_up_id, 1, "rebooked", wrong),
        )
    resolve(waiting.follow_up_id, 1)
    lost_now = {s.session_id for s in read_follow_ups(*care).unassigned}
    assert today["WAIT"] not in lost_now and today["SHORT"] not in lost_now
    # What was settled before the session was lost does not cover the loss.
    lose(today["WAIT"])
    assert today["WAIT"] in {s.session_id for s in read_follow_ups(*care).unassigned}
    again = incident(affected("WAIT"), affected("CALLED"))
    assert again[today["WAIT"]].follow_up_id != waiting.follow_up_id

    # Two later bookings of one patient cannot both be the same replacement.
    twice = roster(date(2026, 10, 23), "MISS")["MISS"]
    followed = AffectedSession(
        session_id=new, owner_id=AVERY, due_at=due, action="rebook"
    )
    second = incident(followed)[new]
    resolve(second.follow_up_id, 1, "rebooked", twice)
    # From any of the three, the whole way from the original booking is visible.
    chain = [today["MISS"], new, twice]
    for one in chain:
        way = read_history(*care, one)
        assert [s.session_id for s in way.bookings] == chain
        assert [(m.from_session_id, m.to_session_id) for m in way.moves] == [
            (chain[0], chain[1]),
            (chain[1], chain[2]),
        ]
    alone = read_history(*care, today["SHORT"])
    assert (len(alone.bookings), alone.moves) == (1, ())
    refused("not_found", lambda: read_history(*care, uuid4()))
    extra = roster(date(2026, 10, 22), "MISS")["MISS"]
    lose(extra)
    third = incident(followed.model_copy(update={"session_id": extra}))[extra]
    refused(
        "wrong_replacement",
        lambda: resolve(third.follow_up_id, 1, "rebooked", twice),
    )

    def direct(engine: Engine, statement: str, *states: str) -> None:
        try:
            with engine.begin() as conn:
                for name, value in (
                    ("operator_id", OPERATOR),
                    ("site_id", PLACE),
                    ("entity_id", "site"),
                    ("principal_id", BLAIR),
                    ("assignment_id", LEAD.assignment_id),
                ):
                    conn.exec_driver_sql(
                        "SELECT set_config(%s,%s,true)", (f"care.{name}", str(value))
                    )
                conn.exec_driver_sql(statement)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", None) in states, error
            return
        raise AssertionError("Expected denial: " + statement)

    # Even the service's own login cannot end the work as a manager.
    direct(
        runtime,
        f"""INSERT INTO follow_up (operator_id,site_id,event_id,link_id,revision,
                owner_id,due_at,action,state,reason,actor_id)
            SELECT operator_id,site_id,event_id,link_id,2,owner_id,due_at,action,
                'done','x','{BLAIR}' FROM follow_up
            WHERE link_id = '{third.follow_up_id}'""",
        "42501",
    )
    for table in ("incident", "incident_booking", "follow_up"):
        direct(runtime, f"DELETE FROM {table}", "42501")
        direct(admin, f"DELETE FROM {table}", "23514", "55000")
    print("Verified follow-ups of missed and shortened sessions on PostgreSQL.")
