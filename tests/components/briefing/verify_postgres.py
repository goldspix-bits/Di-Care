"""Texts and answers that agree with the lists behind them, under real grants."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.assist.briefing.contracts import BriefingDecisionRequest, BriefingRequest
from app.assist.briefing.service import (
    decide_briefing,
    draft_briefing,
    read_briefing,
)
from app.assist.gateway import StandIn
from app.assist.questions.contracts import Question
from app.assist.questions.service import ask
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.reporting.digest.contracts import RevisionRequest
from app.reporting.digest.service import read_digest, revise_digest
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountRequest
from app.stock.counts.service import record_count
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY

OPERATOR = PRIMARY.operator_id
ONE, TWO = UUID(int=142_001), UUID(int=142_002)
LOOP, STATION = UUID(int=142_003), UUID(int=142_004)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> dict[str, Binding]:
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT SELECT, INSERT ON public.briefing, public.briefing_decision,
                public.digest_revision, public.digest_source, public.digest_delivery,
                public.metric_run, public.metric_member, public.metric_value,
                public.count_snapshot, public.snapshot_movement TO scope_reader""")
        region: Any = run(
            "SELECT region_id FROM site WHERE operator_id = %s AND id = %s",
            (OPERATOR, PRIMARY.site_id),
        ).scalar_one()
        for place in (ONE, TWO):
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
                (OPERATOR, place, region, f"BRIEF-{place.int % 10}"),
            )
            run(
                """INSERT INTO centre_loop (operator_id,site_id,loop_id,version,status,
                       policy_id) VALUES (%s,%s,%s,1,'held',%s)""",
                (OPERATOR, place, LOOP, uuid4()),
            )
            run(
                """INSERT INTO centre_station (operator_id,site_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s)""",
                (OPERATOR, place, STATION, LOOP),
            )
        for n, (name, person, role, place) in enumerate(
            (
                ("manager", AVERY, "manager", ONE),
                ("elsewhere", AVERY, "manager", TWO),
                ("nurse", BLAIR, "capture", ONE),
                ("nurse two", BLAIR, "capture", TWO),
                ("clerk", BLAIR, "billing", ONE),
                ("other manager", BLAIR, "manager", TWO),
            )
        ):
            grant = UUID(int=142_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OPERATOR, grant, person, place, role),
            )
            people[name] = Binding(
                subject=str(person), role=role,
                scope=Scope(OPERATOR, person, place, None, grant),
            )  # fmt: skip
    return people


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin)
    access = Access(
        runtime,
        "demo",
        tuple(people.values()),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    manager, nurse = people["manager"], people["nurse"]
    with admin.connect() as conn:
        today: date = conn.exec_driver_sql(
            "SELECT timezone('UTC', now())::date"
        ).scalar_one()
    this = today - timedelta(days=today.weekday())
    week, before = this - timedelta(days=7), this - timedelta(days=14)

    def now() -> datetime:
        return datetime.now(UTC)

    def deliver(by: Binding, start: date, captures: str) -> None:
        """One letter for each session: b scanned, m typed in, - no use."""
        site = by.scope.site_id
        day = start + timedelta(days=1)
        rows = "".join(
            f"Q{start:%m%d}-{n},BRIEF-{site.int % 10},{day},AM,Q{n},HD,PAYER\n"
            for n in range(len(captures))
        )
        content = (HEADER + rows).encode()
        commit_roster(
            access, by.subject, by, uuid4(), content, sha256(content).hexdigest(),
            day, now(),
        )  # fmt: skip
        with admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")

            def event() -> UUID:
                """What happened then, as the commands would have kept it."""
                made = uuid4()
                run(
                    """INSERT INTO observation (operator_id,event_id,site_id,actor_id,
                           event_type,schema_version,correlation_id,occurred_at,
                           business_date,site_timezone,payload)
                       VALUES (%s,%s,%s,%s,'synthetic.history',1,%s,%s,%s,'UTC','{}')""",
                    (
                        OPERATOR,
                        made,
                        site,
                        BLAIR,
                        made,
                        datetime.combine(day, time(9), UTC),
                        day,
                    ),
                )
                return made

            for n, letter in enumerate(captures):
                session, patient = run(
                    """UPDATE care_session s SET state='completed', station_id=%s,
                           loop_version=1
                       FROM import_row r
                       WHERE (r.operator_id, r.batch_id, r.line)
                             = (s.operator_id, s.batch_id, s.line)
                         AND s.site_id = %s AND r.payload->>'source_booking_id' = %s
                       RETURNING s.id, s.patient_ref""",
                    (STATION, site, f"Q{start:%m%d}-{n}"),
                ).one()
                for ordinal, kind in ((2, "started"), (3, "completed")):
                    run(
                        """INSERT INTO session_event (operator_id,site_id,session_id,
                               ordinal,kind,event_id,observed_at,actor_id)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (OPERATOR, site, session, ordinal, kind, event(),
                         datetime.combine(day, time(6 + ordinal), UTC), BLAIR),
                    )  # fmt: skip
                if letter != "-":
                    serial = uuid4()
                    run(
                        """INSERT INTO serial_unit (operator_id,site_id,id,serial,owner,
                               max_uses,issued_location,patient_ref,provenance_ref,actor_id)
                           VALUES (%s,%s,%s,%s,'BYO',5,'CHAIRSIDE',%s,'synthetic',%s)""",
                        (
                            OPERATOR,
                            site,
                            serial,
                            f"B-{serial.hex[:12]}".upper(),
                            patient,
                            BLAIR,
                        ),
                    )
                    run(
                        """INSERT INTO serial_use (operator_id,site_id,session_id,
                               serial_id,use_no,patient_ref,capture,verification_kind,
                               verified_by,event_id,actor_id)
                           VALUES (%s,%s,%s,%s,1,%s,%s,'operator_lot',%s,%s,%s)""",
                        (OPERATOR, site, session, serial, patient,
                         "barcode" if letter == "b" else "manual", BLAIR, event(),
                         BLAIR),
                    )  # fmt: skip

    def report(by: Binding, start: date) -> UUID:
        body = RevisionRequest(requested_at=now(), previous_revision=0, reason="made")
        done = revise_digest(access, by.subject, by, uuid4(), start, body)
        return done.result.digest.digest_id

    # Site 1 falls from 4 of 4 to 2 of 4. Site 2 rises from 1 of 2 to 2 of 2.
    deliver(nurse, before, "bbbb")
    deliver(nurse, week, "bbm-")
    deliver(people["nurse two"], before, "bm")
    deliver(people["nurse two"], week, "bb")
    report(manager, before)
    digest = report(manager, week)
    report(people["elsewhere"], before)
    report(people["elsewhere"], week)

    def draft(reader: Any, by: Binding = manager) -> Any:
        body = BriefingRequest(requested_at=now())
        return draft_briefing(
            access, by.subject, by, reader, uuid4(), digest, body
        ).result.briefing

    def says(answer: object) -> Any:
        class Told(StandIn):
            def draft(self, facts: list[dict[str, Any]]) -> object:
                if isinstance(answer, Exception):
                    raise answer
                return answer

        return Told()

    # Each figure can be worked out from the frozen report.
    text = draft(StandIn())
    assert text.outcome == "drafted"
    facts = {fact.source: fact for fact in text.facts}
    assert facts["verified_coverage"].text == (
        "Sessions with only scanned dialyzers: 2 of 4, 50.0%. "
        "The week before: 4 of 4, 100.0%."
    )
    frozen = read_digest(access, manager.subject, manager, digest)
    values = {v.metric: v for v in frozen.content.summary.run.values}
    assert values["verified_coverage"].numerator == 2
    assert [s.hypothesis for s in text.sentences][-1] is True
    assert all(s.facts for s in text.sentences)

    # A wrong number, an unmarked cause or an outage leaves the plain report.
    first = text.facts[0].fact_id
    for answer, outcome in (
        ([{"text": "3 of 4.", "facts": [first], "hypothesis": False}], "refused"),
        (
            [
                {
                    "text": "It fell because staff changed.",
                    "facts": [first],
                    "hypothesis": False,
                }
            ],
            "refused",
        ),
        ("All is well", "refused"),
        (TimeoutError(), "unavailable"),
    ):
        spoiled = draft(says(answer))
        assert (spoiled.outcome, spoiled.sentences) == (outcome, ()), answer
    assert (
        read_digest(access, manager.subject, manager, digest).content_hash
        == frozen.content_hash
    )

    # A person decides once. Nobody without the report sees a text about it.
    def decide(briefing_id: UUID, by: Binding = manager) -> Any:
        body = BriefingDecisionRequest(
            decided_at=now(), verdict="approve", reason="checked"
        )
        return decide_briefing(
            access, by.subject, by, uuid4(), briefing_id, body
        ).result.briefing.decision

    refused("nothing_drafted", lambda: decide(spoiled.briefing_id))
    refused("not_found", lambda: decide(text.briefing_id, people["other manager"]))
    assert decide(text.briefing_id).verdict == "approve"
    refused("already_decided", lambda: decide(text.briefing_id))
    other = people["other manager"]
    refused("not_found", lambda: read_briefing(access, other.subject, other, digest))
    seen = read_briefing(access, manager.subject, manager, digest).briefing
    # The newest attempt failed, so whoever decides is told so.
    assert seen and seen.outcome == "unavailable"

    # Questions. The largest open difference is at site 2.
    for by, amount in ((nurse, 3), (people["nurse two"], 5)):
        site = by.scope.site_id
        item, lot = uuid4(), uuid4()
        catalogue = Catalogue(runtime)
        unit = uuid4()
        catalogue.add_item(by.scope, item, f"Q-{site.int % 10}", "box")
        catalogue.add_conversion(by.scope, unit, item, 1, "box", "1")
        catalogue.receive(
            by.scope, uuid4(), "supplier", f"Q-{site.int}", uuid4(), item, unit, "10",
            lot, f"LOT-{site.int}", today + timedelta(days=90), uuid4(),
        )  # fmt: skip
        count = CountRequest.model_validate(
            dict(
                counted_at=datetime.combine(week + timedelta(days=2), time(9), UTC),
                lines=[
                    dict(
                        item_id=item,
                        lot_id=lot,
                        observed=str(amount),
                        unit_cost=dict(minor=60_000, currency="INR"),
                    )
                ],
            )
        )
        record_count(access, by.subject, by, uuid4(), count, None)

    def question(words: str, by: Binding = manager, **more: Any) -> Any:
        body = Question(text=words, **more)
        return ask(access, by.subject, by, StandIn(), body)

    stock = question("Which site had the largest stock difference last week?")
    assert stock.text.startswith(
        "BRIEF-2 has the largest open difference: INR 3,000.00"
    )
    assert [line.text for line in stock.lines] == [
        "BRIEF-2: 1 open, INR 3,000.00",
        "BRIEF-1: 1 open, INR 1,800.00",
    ]
    vague = question("Where did scan coverage fall?")
    assert (vague.outcome, vague.weeks[0], vague.lines) == ("clarify", week, ())
    fell = question("Where did scan coverage fall?", week_start=week)
    assert fell.text == "Scan coverage fell at 1 of 2 sites."
    assert [line.text for line in fell.lines] == [
        "BRIEF-1: 2 of 4 sessions, 50.0%, down 50.0 points from 4 of 4.",
        "BRIEF-2: 2 of 2 sessions, 100.0%, up 50.0 points from 1 of 2.",
    ]
    assert question("scan coverage", week_start=this).outcome == "declined"
    # Only the sites and lists of whoever asks. A refusal gives no total.
    alone = question("scan coverage last week", other)
    assert [line.text[:7] for line in alone.lines] == ["BRIEF-2"]
    assert "of 1 sites" in alone.text
    clerk = people["clerk"]
    closed = question("Which site had the largest stock difference last week?", clerk)
    assert (closed.outcome, closed.lines) == ("declined", ())
    assert "3,000" not in closed.text
    review = question("Which services need review?", clerk)
    assert review.text == "No service needs review."
    assert question("Which services need review?").outcome == "declined"
    shift = question("What is at risk next shift?", nurse)
    assert shift.text.startswith("No shift is booked")
    for words in ("Delete every session", "'; DROP TABLE site; --", "Who is ill?"):
        assert question(words).outcome == "declined"
    # Someone who lost the role gets nothing more.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (manager.scope.assignment_id,),
        )
    try:
        question("scan coverage last week")
    except PermissionError:
        pass
    else:
        raise AssertionError("An ended role still got an answer")

    for engine, statement in (
        (runtime, "UPDATE briefing SET outcome = 'drafted'"),
        (admin, "DELETE FROM briefing_decision"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    print("Verified texts and answers that hold only the figures behind them.")
