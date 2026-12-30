"""Make one Monday digest, whoever forces it and whenever a worker stops."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import Engine, event
from sqlalchemy.exc import DBAPIError

from app.followup.contracts import (
    AffectedSession,
    IncidentRequest,
    ResolveRequest,
)
from app.followup.service import open_incident, resolve_follow_up
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.reporting.digest import service
from app.reporting.digest.contracts import Digest, RevisionRequest
from app.reporting.digest.service import (
    list_digests,
    read_digest,
    revise_digest,
    run_monday,
    to_pdf,
)
from app.sessions.contracts import UndeliveredRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    UnscannedStock,
    commit_roster,
    read_roster,
    record_undelivered,
)
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY, REGION

# A site of its own, because a digest counts everything there.
PLACE = UUID(int=150_900)
OPERATOR = PRIMARY.operator_id
DANA = UUID(int=150_050)
NURSE = Scope(OPERATOR, AVERY, PLACE, None, UUID(int=150_901))
LEAD = Scope(OPERATOR, BLAIR, PLACE, None, UUID(int=150_902))
HEAD = Scope(OPERATOR, DANA, PLACE, None, UUID(int=150_903))
LOOP, STATION = UUID(int=150_001), UUID(int=150_002)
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
            GRANT SELECT, INSERT ON public.digest_revision, public.digest_source,
                public.digest_delivery TO scope_reader;
            GRANT EXECUTE ON FUNCTION public.digest_recipients(),
                public.digest_superseded(date, integer),
                public.holds_relation(text), public.works_here(uuid) TO scope_reader;
            GRANT SELECT, INSERT ON public.incident, public.incident_booking,
                public.follow_up TO scope_reader;
            GRANT SELECT, INSERT ON public.metric_run, public.metric_member,
                public.metric_value TO scope_reader;
            GRANT SELECT ON public.comparison_case, public.invoice_fact, public.expense,
                public.adjustment, public.adjustment_decision, public.handover_task,
                public.loop_hold, public.asset_reading, public.asset_meter,
                public.loop_policy, public.loop_check, public.centre_station
                TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (fence, lease_until, attempt, finished_at)
                ON public.job_lease TO scope_reader
        """)
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject) VALUES (%s,%s,'demo',%s)",
            (OPERATOR, DANA, str(DANA)),
        )
        run(
            "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
            (OPERATOR, PLACE, REGION, str(PLACE)),
        )
        for scope, role in ((NURSE, "capture"), (LEAD, "manager"), (HEAD, "manager")):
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
        run(
            "INSERT INTO loop_policy VALUES (%s,%s,NULL,DEFAULT,%s,%s,1,60)",
            (OPERATOR, PLACE, uuid4(), LOOP),
        )
        run(
            "INSERT INTO loop_check VALUES (%s,%s,NULL,DEFAULT,%s,1,'tds','ppm',50,30)",
            (OPERATOR, PLACE, LOOP),
        )


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    nurse = Binding(subject=str(AVERY), role="capture", scope=NURSE)
    lead = Binding(subject=str(BLAIR), role="manager", scope=LEAD)
    head = Binding(subject=str(DANA), role="manager", scope=HEAD)
    access = Access(
        runtime,
        "demo",
        (nurse, lead, head),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    care, manage, chief = ((access, b.subject, b) for b in (nurse, lead, head))

    def now() -> datetime:
        return datetime.now(UTC)

    today = now().date()
    week = today - timedelta(days=today.weekday() + 7)
    day = week + timedelta(days=2)
    content = (
        HEADER + "".join(f"DG{n},{PLACE},{day},AM,DG{n},HD,PAYER\n" for n in range(3))
    ).encode()
    commit_roster(*care, uuid4(), content, sha256(content).hexdigest(), day, now())
    sessions = read_roster(*care, day).sessions
    for view in sessions[:2]:
        body = UndeliveredRequest(occurred_at=now(), outcome="missed", reason="ill")
        record_undelivered(*care, uuid4(), view.booking_id, 1, body, UnscannedStock())
    affected = AffectedSession(
        session_id=sessions[0].session_id, owner_id=AVERY, action="rebook",
        due_at=now() + timedelta(hours=3),
    )  # fmt: skip
    followed = IncidentRequest(opened_at=now(), reason="ill", sessions=(affected,))
    opened = open_incident(*care, uuid4(), followed).result.incident

    def total(table: str) -> int:
        with admin.connect() as conn:
            found: int = conn.exec_driver_sql(
                f"SELECT count(*) FROM {table} WHERE site_id = %s", (PLACE,)
            ).scalar_one()
        return found

    def soon() -> None:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """UPDATE job_lease SET lease_until = now() - interval '1 second'
                   WHERE finished_at IS NULL AND site_id = %s""",
                (PLACE,),
            )

    denied(lambda: run_monday(*care))
    assert list_digests(*manage).digests == ()

    # The worker stops after it took the job. Nobody else touches it until its
    # lease ends.
    class Killed(BaseException):
        pass

    with patch.object(service, "_make", side_effect=Killed):
        try:
            run_monday(*manage)
        except Killed:
            pass
    assert run_monday(*manage) is None and total("digest_revision") == 0
    soon()
    # The next one stops after the digest is saved, but before the job is finished.
    with patch.object(service, "finish_job", side_effect=Killed):
        try:
            run_monday(*manage)
        except Killed:
            pass
    assert total("digest_revision") == 1
    soon()
    # Monday is forced again and again, by several workers.
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: run_monday(*manage), range(8)))
    assert run_monday(*chief) is None
    assert total("digest_revision") == 1 and total("digest_delivery") == 2

    # Each manager has it once. The nurse has none.
    (mine,), (theirs,) = (list_digests(*who).digests for who in (manage, chief))
    assert mine == theirs and (mine.week_start, mine.revision) == (week, 1)
    denied(lambda: list_digests(*care))
    denied(lambda: read_digest(*care, mine.digest_id))
    refused("not_found", lambda: read_digest(*manage, uuid4()))

    # A reading that arrives and closes a hold while the digest is made cannot fall
    # between two looks: both come from one statement.
    seen: list[str] = []

    def note(conn: object, cursor: object, sql: str, *rest: object) -> None:
        seen.append(sql)

    event.listen(runtime, "before_cursor_execute", note)
    with scoped_transaction(runtime, manage[2].scope) as conn:
        service._collect(conn, mine.digest_id)
    event.remove(runtime, "before_cursor_execute", note)
    assert len([s for s in seen if "loop_check" in s or "loop_hold" in s]) == 1

    first = read_digest(*manage, mine.digest_id)
    found = first.content
    assert found.summary.run.run_id == mine.digest_id
    assert found.summary.run.unresolved_sessions == 1
    assert found.summary.run.values[0].denominator in (0, None)
    queue = found.queue
    assert [(m.loop_id, m.kind) for m in queue.missing_readings] == [(LOOP, "tds")]
    assert (queue.follow_ups.open, queue.follow_ups.past_due) == (1, 0)
    assert queue.unassigned_sessions == 1
    # Three sources never recorded anything here. That is stale, not zero.
    stale = {s.kind for s in found.sources if s.stale}
    assert stale == {"uses", "readings", "billing"} and found.freshness == "stale"
    assert first.content_hash == sha256(found.model_dump_json().encode()).hexdigest()
    document = to_pdf(first)
    for words in (
        b"Out of date: uses, readings, billing", first.content_hash.encode(),
        b"Readings missing now: 1", b"Revision 1",
    ):  # fmt: skip
        assert words in document, words

    # Later facts change neither the digest nor its document.
    body = UndeliveredRequest(occurred_at=now(), outcome="missed", reason="ill")
    record_undelivered(
        *care, uuid4(), sessions[2].booking_id, 1, body, UnscannedStock()
    )
    assert read_digest(*chief, mine.digest_id) == first
    assert to_pdf(read_digest(*chief, mine.digest_id)) == document

    # What the care team ended no longer waits for anybody.
    (settled,) = opened.follow_ups
    ending = ResolveRequest(
        resolved_at=now(), previous_revision=1, resolution="done", reason="seen"
    )
    resolve_follow_up(*care, uuid4(), settled.follow_up_id, ending)

    # A correction is a labelled revision, once, and the old one stays.
    def revise(seen: int, key: UUID | None = None, start: date = week) -> Digest:
        request = RevisionRequest(
            requested_at=now(), previous_revision=seen, reason="late_outcomes"
        )
        return revise_digest(*manage, key or uuid4(), start, request).result.digest

    denied(
        lambda: revise_digest(
            *care, uuid4(), week,
            RevisionRequest(requested_at=now(), previous_revision=1, reason="x"),
        )
    )  # fmt: skip
    refused("stale_revision", lambda: revise(0))
    refused("stale_revision", lambda: revise(2))
    refused("week_not_over", lambda: revise(0, start=week + timedelta(days=7)))

    def race(_: int) -> str:
        try:
            revise(1)
        except Refused as error:
            return error.code
        return "won"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(race, range(4))) == ["stale_revision"] * 3 + ["won"]
    newest, oldest = list_digests(*manage).digests
    # No worker ran in an earlier week. A manager can still ask for its digest.
    missed = revise(0, start=week - timedelta(days=7))
    assert (missed.revision, missed.superseded) == (1, False)
    refused("stale_revision", lambda: revise(0, start=week - timedelta(days=7)))
    refused("invalid_week", lambda: revise(0, start=week - timedelta(days=6)))
    assert (newest.revision, newest.reason, newest.superseded) == (
        2,
        "late_outcomes",
        False,
    )
    assert (oldest.digest_id, oldest.superseded) == (mine.digest_id, True)
    second = read_digest(*manage, newest.digest_id)
    assert second.content.summary.run.unresolved_sessions == 0
    waiting = second.content.queue
    assert (waiting.unassigned_sessions, waiting.follow_ups.open) == (2, 0)
    assert b"Revision 2, late outcomes" in to_pdf(second)
    assert run_monday(*manage) is None and total("digest_delivery") == 6

    # A role that ends takes the inbox and every document with it.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (LEAD.assignment_id,),
        )
    for call in (
        partial(list_digests, *manage),
        partial(read_digest, *manage, mine.digest_id),
        partial(run_monday, *manage),
    ):
        denied(call)
    assert len(list_digests(*chief).digests) == 3
    request = RevisionRequest(
        requested_at=now(), previous_revision=2, reason="new_manager"
    )
    third = revise_digest(*chief, uuid4(), week, request).result.digest
    assert third.revision == 3 and total("digest_delivery") == 7

    # A new manager starts with the next digest, not with the old ones.
    late = Scope(OPERATOR, AVERY, PLACE, None, UUID(int=150_904))
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'manager','v1',
                now()-interval '1 minute',now()+interval '1 day')""",
            (OPERATOR, late.assignment_id, AVERY, PLACE),
        )
    newcomer = Binding(subject=str(AVERY), role="manager", scope=late)
    fresh = (
        Access(
            runtime,
            "demo",
            (newcomer,),
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        ),
        str(AVERY),
        newcomer,
    )
    assert list_digests(*fresh).digests == ()
    refused("not_found", lambda: read_digest(*fresh, third.digest_id))

    def direct(engine: Engine, statement: str, *states: str) -> None:
        try:
            with engine.begin() as conn:
                for name, value in (
                    ("operator_id", OPERATOR),
                    ("site_id", PLACE),
                    ("entity_id", "site"),
                    ("principal_id", DANA),
                    ("assignment_id", HEAD.assignment_id),
                ):
                    conn.exec_driver_sql(
                        "SELECT set_config(%s,%s,true)", (f"care.{name}", str(value))
                    )
                conn.exec_driver_sql(statement)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", None) in states, error
            return
        raise AssertionError("Expected denial: " + statement)

    # The service's login can deliver to nobody but a present manager.
    for person in (uuid4(), BLAIR):
        direct(
            runtime,
            f"""INSERT INTO digest_delivery (operator_id,site_id,digest_id,
                    recipient_id,actor_id)
                VALUES ('{OPERATOR}','{PLACE}','{third.digest_id}','{person}','{DANA}')""",
            "42501",
        )
    direct(
        admin,
        f"""INSERT INTO digest_revision (operator_id,site_id,id,week_start,revision,
                reason,content,content_hash,freshness,actor_id)
            SELECT operator_id,site_id,id,week_start,4,reason,'{{}}',content_hash,
                freshness,actor_id FROM digest_revision
            WHERE id = '{third.digest_id}'""",
        "23514",
    )
    for table in ("digest_revision", "digest_source", "digest_delivery"):
        direct(runtime, f"DELETE FROM {table}", "42501")
        direct(admin, f"DELETE FROM {table}", "23514", "55000")
    with admin.connect() as conn:
        kept: str = conn.exec_driver_sql(
            "SELECT content FROM digest_revision WHERE id = %s", (mine.digest_id,)
        ).scalar_one()
    assert json.loads(kept)["freshness"] == "stale"
    print("Verified one Monday digest for each manager, its revisions and its end.")
