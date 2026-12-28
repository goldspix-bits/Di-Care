"""Prove what a later review of billing, follow-ups and weekly reports asked for."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Connection, Engine

from app.finance.comparison.contracts import CompareRequest, InvoiceImport
from app.finance.comparison.service import compare_day, import_invoices, read_review
from app.finance.comparison.terms import BillingTerm
from app.finance.contracts.fixture import import_fixture_rates
from app.finance.expenses.contracts import ExpenseDecisionRequest, ExpenseRequest
from app.finance.expenses.exporter import export_pending
from app.finance.expenses.policy import ExpensePolicy
from app.finance.expenses.service import decide_expense, request_expense
from app.followup import service as followups
from app.followup.contracts import (
    AffectedSession,
    IncidentRequest,
    PlanRequest,
    Proposal,
    ResolveRequest,
)
from app.followup.service import (
    open_incident,
    plan_follow_up,
    read_follow_ups,
    read_incident,
    resolve_follow_up,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.reporting.digest.contracts import RevisionRequest
from app.reporting.digest.service import list_digests, read_digest, revise_digest
from app.reporting.metrics.contracts import RunRequest
from app.reporting.metrics.service import read_run, read_sessions, run_week
from app.reporting.summary.service import read_summary
from app.sessions.contracts import UndeliveredRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    UnscannedStock,
    commit_roster,
    read_roster,
    read_session,
    record_undelivered,
)
from tests.doubles.receiver import Receiver
from tools.ci.services.identity import (
    AVERY,
    BLAIR,
    PRIMARY,
    REGION,
    X,
    denied,
    plain_owner,
)

OPERATOR = PRIMARY.operator_id
PLACE, DREW, ELLIS = (UUID(int=n) for n in (180_900, 180_901, 180_902))
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
# Everybody has one role here. The substitute's cover ended, but not the assignment.
GRANTS = {
    "nurse": (AVERY, "capture"),
    "clerk": (AVERY, "billing"),
    "lead": (BLAIR, "manager"),
    "approver": (ELLIS, "approver"),
    "covering": (DREW, "manager"),
}
OLD_RATE, NEW_RATE = UUID(int=180_910), UUID(int=180_911)
WAITING = """SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'"""


def somebody_waits(admin: Engine) -> bool:
    """Each look needs its own transaction, because one transaction sees one state."""
    with admin.connect() as conn:
        return bool(conn.exec_driver_sql(WAITING).scalar_one())


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def now() -> datetime:
    return datetime.now(UTC)


def scope(name: str) -> Scope:
    grant = UUID(int=180_920 + list(GRANTS).index(name))
    return Scope(OPERATOR, GRANTS[name][0], PLACE, X, grant)


def seed(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        for person in (DREW, ELLIS):
            run(
                "INSERT INTO principal (operator_id,id,issuer,subject)"
                " VALUES (%s,%s,'demo',%s)",
                (OPERATOR, person, str(person)),
            )
        run(
            "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
            (OPERATOR, PLACE, REGION, str(PLACE)),
        )
        run("INSERT INTO site_entity VALUES (%s,%s,%s)", (OPERATOR, PLACE, X))
        for name, (person, role) in GRANTS.items():
            run(
                """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,
                       relation,model_version,starts_at,expires_at,delegated_from)
                   VALUES (%s,%s,%s,%s,%s,%s,'v1',now()-interval '1 hour',
                           now()+interval '1 day',%s)""",
                (
                    OPERATOR, scope(name).assignment_id, person, PLACE, X, role,
                    scope("lead").assignment_id if name == "covering" else None,
                ),
            )  # fmt: skip
        run(
            """INSERT INTO cover_grant (operator_id,assignment_id,delegate_id,starts_at,
                   ends_at) VALUES (%s,%s,%s,now()-interval '1 hour',
                   now()-interval '1 minute')""",
            (OPERATOR, scope("covering").assignment_id, DREW),
        )
        rates = [
            dict(
                operator_id=str(OPERATOR), site_id=str(PLACE), entity_id=str(X),
                key=dict(
                    setting="centre", payer="PAYER", contract=contract, package="HD",
                    service="HD-FIRST",
                ),
                effective_from="2020-01-01", effective_until=None,
                price=dict(
                    amount_minor=amount, currency="INR", rate_revision=str(revision),
                    mapping_revision=str(UUID(int=180_912)), package_version=1,
                    disposition="FIRST",
                ),
            )
            for contract, amount, revision in (
                ("OLD", 250_000, OLD_RATE), ("NEW", 270_000, NEW_RATE),
            )
        ]  # fmt: skip
        import_fixture_rates(conn, json.dumps(rates))


def terms(contract: str) -> tuple[BillingTerm, ...]:
    return (
        BillingTerm(
            booked_service="HD", payer="PAYER", ownership="FIRST", setting="centre",
            contract=contract, package="HD", service="HD-FIRST", invoice_due_days=7,
        ),
    )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin)
    people = {
        name: Binding(subject=str(person), role=role, scope=scope(name))
        for name, (person, role) in GRANTS.items()
    }

    def by(name: str) -> tuple[Access, str, Binding]:
        who = people[name]
        return (
            Access(
                runtime,
                "demo",
                (who,),
                FixedRoles(),
                patients=PatientKeys(synthetic=True),
            ),
            who.subject,
            who,
        )

    def owner_sql(sql: str, *params: object) -> Any:
        with admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            return conn.exec_driver_sql(sql, params)

    def meets_wait(blocker: Connection) -> None:
        deadline = monotonic() + 10
        while not somebody_waits(admin):
            assert monotonic() < deadline, "The expected lock wait never happened"
            sleep(0.02)

    today = now().date()
    week = today - timedelta(days=today.weekday() + 7)
    ids: dict[str, UUID] = {}
    bookings: dict[str, UUID] = {}

    def book(day: date, *names: str, patient: str | None = None) -> None:
        content = (
            HEADER
            + "".join(f"{n},{PLACE},{day},AM,{patient or n},HD,PAYER\n" for n in names)
        ).encode()
        digest = sha256(content).hexdigest()
        commit_roster(*by("nurse"), uuid4(), content, digest, day, now())
        for view in read_roster(*by("nurse"), day).sessions:
            ids[view.source_booking_id] = view.session_id
            bookings[view.source_booking_id] = view.booking_id

    def deliver(name: str, at: datetime) -> None:
        """Care that ended, as the chairside commands would have stored it."""
        for kind, version, minutes in (("started", 2, 0), ("completed", 3, 240)):
            event = uuid4()
            owner_sql(
                """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
                       event_type,schema_version,correlation_id,occurred_at,business_date,
                       site_timezone,payload)
                   VALUES (%s,%s,%s,%s,%s,'session.changed',1,%s,%s,%s,'UTC','{}')""",
                OPERATOR, event, PLACE, X, AVERY, event, at, at.date(),
            )  # fmt: skip
            columns = {
                "operator_id": OPERATOR, "site_id": PLACE, "entity_id": X,
                "session_id": ids[name], "ordinal": version, "kind": kind,
                "event_id": event, "observed_at": at + timedelta(minutes=minutes),
                "actor_id": AVERY,
            }  # fmt: skip
            owner_sql(
                f"INSERT INTO session_event ({','.join(columns)})"
                f" VALUES ({','.join(['%s'] * len(columns))})",
                *columns.values(),
            )
        owner_sql(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                   status) VALUES (%s,%s,%s,%s,1,'held')""",
            OPERATOR, PLACE, X, ids[name],
        )  # fmt: skip
        owner_sql(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s,%s)""",
            OPERATOR, PLACE, X, ids[name], ids[name],
        )  # fmt: skip
        owner_sql(
            "UPDATE care_session SET state='completed', version=3, station_id=id, loop_version=1 WHERE id=%s",
            ids[name],
        )

    def scanned(name: str, rate: UUID | None = None) -> None:
        owner_sql(
            """INSERT INTO service_disposition (operator_id,site_id,entity_id,session_id,
                   revision,ownership,status,review_reasons,rate_revision,actor_id)
               VALUES (%s,%s,%s,%s,1,'FIRST',%s,%s,%s,%s)""",
            OPERATOR, PLACE, X, ids[name], "confirmed" if rate else "review",
            [] if rate else ["missing_rate"], rate, AVERY,
        )  # fmt: skip

    def bill(name: str, day: date, amount: int, revision: int, contract: str) -> None:
        line = dict(
            source="ledger", line_ref=f"INV-{name}", revision=revision,
            source_booking_id=name, service_date=day, code="HD-FIRST",
            amount_minor=amount, currency="INR", ownership="FIRST",
        )  # fmt: skip
        body = InvoiceImport.model_validate(dict(occurred_at=now(), lines=[line]))
        import_invoices(*by("clerk"), uuid4(), body, terms(contract))

    def lose(name: str) -> None:
        body = UndeliveredRequest(occurred_at=now(), outcome="missed", reason="ill")
        record_undelivered(
            *by("nurse"), uuid4(), bookings[name], 1, body, UnscannedStock()
        )

    # A comparison with a new rate changes the rate of the session as well.
    wednesday = week + timedelta(days=2)
    noon = datetime.combine(wednesday, datetime.min.time(), UTC) + timedelta(hours=12)
    book(wednesday, "RATE", "MISSED")
    deliver("RATE", noon)
    scanned("RATE")
    for revision, (amount, contract, rate) in enumerate(
        ((250_000, "OLD", OLD_RATE), (270_000, "NEW", NEW_RATE)), 1
    ):
        bill("RATE", wednesday, amount, revision, contract)
        review = read_review(*by("clerk"), ids["RATE"]).review
        assert (review.state, review.rate_revision) == ("matched", rate)
        with admin.connect() as conn:
            stored = conn.exec_driver_sql(
                """SELECT rate_revision, status FROM service_disposition
                   WHERE session_id=%s ORDER BY revision DESC LIMIT 1""",
                (ids["RATE"],),
            ).one()
        assert tuple(stored) == (rate, "confirmed"), stored

    # A comparison belongs to an event of its own centre.
    with admin.connect() as conn:
        elsewhere: UUID = conn.exec_driver_sql(
            "SELECT event_id FROM observation WHERE operator_id=%s AND site_id<>%s LIMIT 1",
            (OPERATOR, PLACE),
        ).scalar_one()
    with denied("23503"), scoped_transaction(runtime, scope("clerk")) as conn:
        conn.exec_driver_sql(
            """INSERT INTO comparison_case (operator_id,site_id,entity_id,session_id,
                   revision,supersedes,state,reasons,notes,event_id,actor_id)
               SELECT operator_id,site_id,entity_id,session_id,revision+1,id,'unavailable',
                      '{missing_scan}','{}',%s,%s FROM comparison_case
               WHERE session_id=%s ORDER BY revision DESC LIMIT 1""",
            (elsewhere, AVERY, ids["RATE"]),
        )

    # Billed before the care, and booked for the week before it.
    book(week - timedelta(days=1), "EARLY")
    bill("EARLY", week, 250_000, 1, "OLD")
    # Late on Sunday here. In Kolkata it is already Monday.
    late = datetime.combine(week, datetime.min.time(), UTC) + timedelta(minutes=15)
    deliver("EARLY", late)

    def run() -> UUID:
        key = uuid4()
        body = RunRequest(occurred_at=now(), week_start=week)
        run_week(*by("lead"), key, body)
        return key

    first = run()
    found = read_summary(*by("lead"), first).summary.billing
    # Two were delivered. One comparison came before the care, so it is none.
    assert found.week.matched == 1 and sum(dict(found.week).values()) == 1, found.week
    assert found.not_compared == 1

    # A run keeps the calendar that it used.
    before = (
        read_run(*by("lead"), first),
        read_sessions(*by("lead"), first, "verified_coverage"),
        read_summary(*by("lead"), first),
    )
    owner_sql("UPDATE site SET timezone='Etc/GMT+12' WHERE id=%s", PLACE)
    after = (
        read_run(*by("lead"), first),
        read_sessions(*by("lead"), first, "verified_coverage"),
        read_summary(*by("lead"), first),
    )
    owner_sql("UPDATE site SET timezone='UTC' WHERE id=%s", PLACE)
    assert after == before
    far = RunRequest(occurred_at=now(), week_start=date(9999, 12, 27))
    refused("week_not_started", lambda: run_week(*by("lead"), uuid4(), far))

    # Whoever stands in here can get a task only while the cover lasts.
    def works_here(person: UUID) -> bool:
        with scoped_transaction(runtime, scope("lead")) as conn:
            found: bool = conn.exec_driver_sql(
                "SELECT public.works_here(%s)", (person,)
            ).scalar_one()
        return found

    assert works_here(BLAIR) and not works_here(DREW)

    # Compared again after the care, it counts as every other one.
    body = CompareRequest(occurred_at=now(), service_date=week - timedelta(days=1))
    scanned("EARLY", OLD_RATE)
    compare_day(*by("clerk"), uuid4(), body, terms("OLD"))
    assert read_summary(*by("lead"), first) == before[2]
    found = read_summary(*by("lead"), run()).summary.billing
    assert (found.week.matched, found.not_compared) == (2, 0)

    # With another time zone, the care was on the Sunday before. The bill moves along.
    owner_sql("UPDATE site SET timezone='Etc/GMT+12' WHERE id=%s", PLACE)
    moved = uuid4()
    earlier = RunRequest(occurred_at=now(), week_start=week - timedelta(days=7))
    run_week(*by("lead"), moved, earlier)
    billed = read_summary(*by("lead"), moved).summary.billing
    owner_sql("UPDATE site SET timezone='UTC' WHERE id=%s", PLACE)
    assert (billed.week.matched, billed.not_compared) == (1, 0), billed

    # A run waits for a comparison that already has its time, but is not saved yet.
    thursday = week + timedelta(days=3)
    book(thursday, "OPEN")
    bill("OPEN", thursday, 1_000, 1, "OLD")
    with ThreadPoolExecutor(2) as pool:
        with admin.connect() as conn, conn.begin():
            # The next comparison has to wait for the one that it supersedes.
            conn.exec_driver_sql(
                "SELECT FROM comparison_case WHERE session_id=%s FOR UPDATE",
                (ids["OPEN"],),
            )
            billing = pool.submit(bill, "OPEN", thursday, 2_000, 2, "OLD")
            meets_wait(conn)
            running = pool.submit(run)
            sleep(1)
            assert not running.done()
        billing.result(20)
        second = running.result(20)
    items = read_summary(*by("lead"), second).summary.billing.items
    (open_bill,) = [i for i in items if i.source_booking_id == "OPEN"]
    assert open_bill.invoiced_amount_minor == 2_000

    # Nobody settles a loss that they did not see.
    def follow(name: str) -> tuple[UUID, UUID]:
        body = IncidentRequest(
            opened_at=now(), reason="ill",
            sessions=(
                AffectedSession(
                    session_id=ids[name], owner_id=AVERY, action="rebook",
                    due_at=now() + timedelta(hours=3),
                ),
            ),
        )  # fmt: skip
        found = open_incident(*by("nurse"), uuid4(), body).result.incident
        return found.follow_ups[0].follow_up_id, found.incident_id

    def end(target: UUID, seen: int, state: Any = None, to: str | None = None) -> None:
        body = ResolveRequest(
            resolved_at=now(), previous_revision=seen, reason="seen",
            resolution="rebooked" if to else "done", session_state=state,
            replacement_session_id=ids[to] if to else None,
        )  # fmt: skip
        resolve_follow_up(*by("nurse"), uuid4(), target, body)

    link, _ = follow("MISSED")
    lose("MISSED")
    waiting = "draft"
    assert read_session(*by("nurse"), ids["MISSED"]).state == "missed"
    for state in (None, waiting):
        error = refused("stale_revision", partial(end, link, 1, state))
        assert error.retry == "after_refresh"
    end(link, 1, "missed")
    assert read_follow_ups(*by("nurse")).unassigned == ()

    # Two bookings cannot replace each other, directly or in a circle.
    friday = week + timedelta(days=4)
    book(friday, "R1", "R2", "R3", patient="ROUND")
    links = {name: follow(name) for name in ("R1", "R2", "R3")}
    for name, proposed in (("R1", "R3"), ("R1", "R2")):
        seen = 1 if proposed == "R3" else 2
        plan = PlanRequest(
            planned_at=now(), previous_revision=seen, owner_id=AVERY, action="rebook",
            due_at=now() + timedelta(hours=3),
            proposal=Proposal(service_date=friday, session_id=ids[proposed]),
        )  # fmt: skip
        plan_follow_up(*by("nurse"), uuid4(), links[name][0], plan)
    end(links["R1"][0], 3, None, "R2")
    refused("wrong_replacement", lambda: end(links["R2"][0], 1, None, "R1"))
    end(links["R2"][0], 1, None, "R3")
    refused("wrong_replacement", lambda: end(links["R3"][0], 1, None, "R1"))

    # The history keeps what each step named, and shows one moment.
    (shown,) = read_incident(*by("nurse"), links["R1"][1]).follow_ups
    named = [s.replacement and s.replacement.session_id for s in shown.history]
    assert named == [None, ids["R3"], ids["R2"], ids["R2"]]

    real = followups._incident

    def slow(conn: Connection, incident: UUID) -> Any:
        conn.exec_driver_sql("SELECT count(*) FROM follow_up").scalar_one()
        end(links["R3"][0], 1)
        return real(conn, incident)

    with patch.object(followups, "_incident", slow):
        (shown,) = read_incident(*by("nurse"), links["R3"][1]).follow_ups
    assert (shown.revision, shown.history[-1].revision) == (1, 1)

    # Only a manager makes the report of a week, and says that it is made.
    monday = f"digest:{week}"
    take = """INSERT INTO job_lease (operator_id,site_id,entity_id,job_key,fence,
                  attempt,lease_until,actor_id)
              VALUES (%s,%s,%s,%s,1,1,now()+interval '1 minute',%s)"""
    done = "UPDATE job_lease SET finished_at = clock_timestamp() WHERE job_key = %s"
    for name in ("nurse", "clerk", "lead"):
        with denied("23514"), scoped_transaction(runtime, scope(name)) as conn:
            who = GRANTS[name][0]
            conn.exec_driver_sql(take, (OPERATOR, PLACE, X, monday, who))
            assert name == "lead"
            # There is no report yet.
            conn.exec_driver_sql(done, (monday,))
    made_up = "{}"
    for name in ("nurse", "clerk"):
        with denied("42501"), scoped_transaction(runtime, scope(name)) as conn:
            conn.exec_driver_sql(
                """INSERT INTO digest_revision (operator_id,site_id,entity_id,id,
                       week_start,revision,content,content_hash,freshness,actor_id)
                   SELECT operator_id,site_id,entity_id,id,week_start,1,%s,%s,'fresh',%s
                   FROM metric_run LIMIT 1""",
                (made_up, sha256(made_up.encode()).hexdigest(), GRANTS[name][0]),
            )

    # A digest reaches who manages the place now, and nobody else can read it.
    def revise(previous: int) -> UUID:
        key = uuid4()
        body = RevisionRequest(
            requested_at=now(), previous_revision=previous, reason="again"
        )
        revise_digest(*by("lead"), key, week, body)
        return key

    one = revise(0)
    with admin.connect() as conn:
        got: list[UUID] = conn.exec_driver_sql(
            "SELECT array_agg(recipient_id) FROM digest_delivery WHERE digest_id=%s",
            (one,),
        ).scalar_one()
    assert got == [BLAIR], got

    def visible(name: str) -> tuple[int, int]:
        with scoped_transaction(runtime, scope(name)) as conn:
            row = conn.exec_driver_sql(
                """SELECT (SELECT count(*) FROM digest_revision),
                          (SELECT count(*) FROM digest_source)"""
            ).one()
        return row[0], row[1]

    owner_sql(
        "UPDATE cover_grant SET ends_at=now()+interval '1 hour' WHERE assignment_id=%s",
        scope("covering").assignment_id,
    )
    assert visible("lead") == (1, 5)
    assert visible("nurse") == visible("covering") == (0, 0)
    assert works_here(DREW)
    # Nobody delivers an earlier report to themselves.
    with denied("42501"), scoped_transaction(runtime, scope("covering")) as conn:
        conn.exec_driver_sql(
            """INSERT INTO digest_delivery (operator_id,site_id,entity_id,digest_id,
                   recipient_id,actor_id) VALUES (%s,%s,%s,%s,%s,%s)""",
            (OPERATOR, PLACE, X, one, DREW, DREW),
        )
    two = revise(1)
    refused("stale_revision", lambda: revise(1))
    assert visible("lead")[0] == 2 and visible("covering")[0] == 1
    owner_sql("DELETE FROM digest_delivery WHERE digest_id=%s", two)
    # Somebody else made it while the lead was away. The old one still says so.
    owner_sql("UPDATE digest_revision SET actor_id=%s WHERE id=%s", DREW, two)
    (entry,) = list_digests(*by("lead")).digests
    assert entry.digest_id == one and entry.superseded
    with plain_owner(admin):
        (entry,) = list_digests(*by("lead")).digests
        assert entry.digest_id == one and entry.superseded
        assert visible("lead")[0] == 1
    queue = read_digest(*by("lead"), one).content.queue
    lost = read_follow_ups(*by("lead"))
    assert queue.follow_ups.open == len(lost.follow_ups)
    assert queue.unassigned_sessions == len(lost.unassigned)
    refused(
        "week_not_over",
        lambda: revise_digest(
            *by("lead"), uuid4(), date(9999, 12, 27),
            RevisionRequest(requested_at=now(), previous_revision=0, reason="again"),
        ),
    )  # fmt: skip

    # Whoever began to cover for the requester cannot approve, whatever their own role.
    def ask(source: str) -> UUID:
        body = ExpenseRequest(
            requested_at=now(), source_ref=source, category="maintenance",
            amount_minor=1_000, currency="INR", evidence_ref="bill/7",
        )  # fmt: skip
        policy = ExpensePolicy(limit_minor=500_000, currency="INR")
        done = request_expense(*by("clerk"), uuid4(), body, policy)
        return done.result.expense.expense_id

    def approve(target: UUID) -> None:
        with scoped_transaction(runtime, scope("approver")) as conn:
            proof = issue_proof(
                conn, scope("approver"), "finance.expense.decide", f"expense/{target}",
                Evidence("mfa", now()),
            ).proof_id  # fmt: skip
        body = ExpenseDecisionRequest(
            decided_at=now(), verdict="approve", reason="checked", proof_id=proof
        )
        decide_expense(*by("approver"), uuid4(), target, body)

    bills = [ask(f"TRUTH-{n}") for n in range(3)]
    cover = uuid4()
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,relation,
               model_version,starts_at,expires_at,delegated_from)
           VALUES (%s,%s,%s,%s,%s,'billing','v1',now(),now()+interval '1 day',%s)""",
        OPERATOR, cover, ELLIS, PLACE, X, scope("clerk").assignment_id,
    )  # fmt: skip
    refused("not_independent", lambda: approve(bills[0]))
    owner_sql("DELETE FROM assignment WHERE id=%s", cover)
    approve(bills[0])

    # Nobody invents an answer of the receiver.
    with admin.connect() as conn:
        line: UUID = conn.exec_driver_sql(
            "SELECT id FROM export_line WHERE expense_id=%s", (bills[0],)
        ).scalar_one()

    def invent(name: str) -> None:
        with denied("42501"), scoped_transaction(runtime, scope(name)) as conn:
            conn.exec_driver_sql(
                """INSERT INTO export_ack (operator_id,site_id,entity_id,line_id,status,
                       receiver_ref,actor_id) VALUES (%s,%s,%s,%s,'accepted','MADE-UP',%s)""",
                (OPERATOR, PLACE, X, line, AVERY),
            )

    invent("nurse")
    invent("clerk")

    # New lines cannot keep an old one waiting.
    receiver = Receiver()
    receiver.script = ["drop", "accept", "accept", "accept"]

    def export() -> list[tuple[UUID, str]]:
        with receiver.client() as client:
            return list(export_pending(*by("clerk"), client, seconds=1, most=1))

    assert export() == [(line, "unknown")]
    # A colleague who may send bills reads which try is running, and says it is theirs.
    owner_sql(
        """INSERT INTO assignment (operator_id,id,principal_id,site_id,entity_id,relation,
               model_version,starts_at,expires_at)
           VALUES (%s,%s,%s,%s,%s,'billing','v1',now(),now()+interval '1 day')""",
        OPERATOR, cover, ELLIS, PLACE, X,
    )  # fmt: skip
    colleague = replace(scope("clerk"), principal_id=ELLIS, assignment_id=cover)
    with denied("42501"), scoped_transaction(runtime, colleague) as conn:
        conn.exec_driver_sql(
            """SELECT set_config('care.job_fence', fence::text, true) FROM job_lease
               WHERE job_key = %s""",
            (f"export:{line}",),
        )
        conn.exec_driver_sql(
            """INSERT INTO export_ack (operator_id,site_id,entity_id,line_id,status,
                   receiver_ref,actor_id) VALUES (%s,%s,%s,%s,'accepted','MADE-UP',%s)""",
            (OPERATOR, PLACE, X, line, ELLIS),
        )
    # Nor can they take it over before its time is up, or end that time themselves.
    for change in (
        "fence = fence + 1",
        "lease_until = clock_timestamp() - interval '1 second'",
        "finished_at = clock_timestamp()",
    ):
        with denied("23514"), scoped_transaction(runtime, colleague) as conn:
            conn.exec_driver_sql(
                f"UPDATE job_lease SET {change} WHERE job_key = %s",
                (f"export:{line}",),
            )
    # When it is up, they can start another try, but not say that this one is done.
    sleep(1.1)
    with denied("23514"), scoped_transaction(runtime, colleague) as conn:
        conn.exec_driver_sql(
            "UPDATE job_lease SET finished_at = clock_timestamp() WHERE job_key = %s",
            (f"export:{line}",),
        )
    # Nor that a bill needs no try, or that one is done which has no answer.
    for name, state in (("clerk", "running"), ("nurse", "running"), ("clerk", "done")):
        with denied("23514"), scoped_transaction(runtime, scope(name)) as conn:
            conn.exec_driver_sql(
                """INSERT INTO job_lease (operator_id,site_id,entity_id,job_key,fence,
                       attempt,lease_until,finished_at,actor_id)
                   VALUES (%s,%s,%s,%s,1,1,now()+interval '1 minute',
                           CASE WHEN %s = 'done' THEN now() END,%s)""",
                (OPERATOR, PLACE, X, f"export:{uuid4()}", state, AVERY),
            )
            if name == "clerk":
                conn.exec_driver_sql(
                    """UPDATE job_lease SET finished_at = clock_timestamp()
                       WHERE job_key LIKE 'export:%%' AND finished_at IS NULL
                         AND lease_until > clock_timestamp()"""
                )
    # A lease from before the upgrade names nobody, so nobody ends it early.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            """UPDATE job_lease SET taken_by = NULL,
                   lease_until = now() + interval '1 second' WHERE job_key = %s""",
            (f"export:{line}",),
        )
    with denied("23514"), scoped_transaction(runtime, colleague) as conn:
        conn.exec_driver_sql(
            "UPDATE job_lease SET lease_until = now() WHERE job_key = %s",
            (f"export:{line}",),
        )
    owner_sql("DELETE FROM assignment WHERE id=%s", cover)
    # Also not while it is being sent, not even who may send it.
    invent("nurse")
    invent("clerk")
    sleep(1.1)
    # The answer of the receiver never came, and the time for it is over.
    invent("clerk")
    approve(bills[1])
    approve(bills[2])
    assert export() == [(line, "accepted")]

    # An answer that is late is none, and it keeps no other line back.
    def slowly(request: httpx.Request) -> httpx.Response:
        first = not receiver.requests[known:]
        receiver.requests.append({"key": request.headers["Idempotency-Key"]})
        if first:
            sleep(1.3)
        return httpx.Response(202, json={"status": "delayed"})

    known = len(receiver.requests)
    with httpx.Client(
        base_url="https://ledger.test", transport=httpx.MockTransport(slowly)
    ) as client:
        sent = export_pending(*by("clerk"), client, seconds=1, most=2)
    assert [status for _, status in sent] == ["unknown", "delayed"], sent
    print("Verified billing, follow-ups and reports after their review.")
