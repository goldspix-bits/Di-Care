"""Decide on counted differences with independent people, once, under real grants."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.availability.service import read_availability
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountRequest
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import cases_at, read_cases, record_count
from app.stock.decisions.contracts import (
    Adjustment,
    AdjustmentRequest,
    DecisionRequest,
    ReversalRequest,
)
from app.stock.decisions.service import (
    decide_adjustment,
    read_adjustments,
    request_adjustment,
    request_reversal,
)
from tools.ci.services.identity import BLAIR, COVER, PRIMARY

ITEM = UUID(int=110_000)
LOTS = [UUID(int=110_010 + n) for n in range(8)]
CASEY = UUID(int=110_050)
POLICY = VariancePolicy(value_threshold_minor=1, currency="INR")
TABLES = (
    "adjustment", "adjustment_decision", "movement_link", "stock_movement",
    "observation", "command_receipt", "event_outbox",
)  # fmt: skip


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> dict[str, Binding]:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.adjustment TO scope_reader;
            GRANT SELECT ON public.adjustment_decision, public.movement_link
                TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event)
                ON public.step_up_proof TO scope_reader;
            GRANT SELECT ON public.variance_reason TO scope_reader;
            GRANT EXECUTE ON FUNCTION
                public.decide_adjustment(uuid, uuid, text, uuid, text) TO scope_reader
        """)
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject) VALUES (%s,%s,'demo',%s)",
            (owner[0], CASEY, str(CASEY)),
        )
        for n, (name, person, role) in enumerate(
            (
                ("casey", CASEY, "checker"),
                ("self", PRIMARY.principal_id, "checker"),
                ("delegate", BLAIR, "checker"),
                ("counter", CASEY, "capture"),
            )
        ):
            grant = UUID(int=110_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            people[name] = Binding(
                subject=str(person),
                role=role,
                scope=Scope(owner[0], person, *owner[1:], grant),
            )
        if not run(
            """SELECT EXISTS (SELECT FROM assignment WHERE relation = 'warehouse'
               AND principal_id = %s AND expires_at > now())""",
            (PRIMARY.principal_id,),
        ).scalar_one():
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'warehouse','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], UUID(int=110_990), PRIMARY.principal_id, *owner[1:]),
            )
    catalogue = Catalogue(runtime)
    catalogue.add_item(PRIMARY, ITEM, "DECIDE-0", "each")
    catalogue.add_conversion(PRIMARY, UUID(int=110_100), ITEM, 1, "each", "1")
    for n, lot in enumerate(LOTS):
        catalogue.receive(
            PRIMARY, UUID(int=110_200 + n), "supplier", f"DECIDE-GRN-{n}",
            UUID(int=110_300 + n), ITEM, UUID(int=110_100), "140", lot, f"DECIDE-{n}",
            date(2099, 1, 1), UUID(int=110_400 + n),
        )  # fmt: skip
    return people


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin, runtime)
    casey, own, delegate = (people[n] for n in ("casey", "self", "delegate"))
    avery, blair = (
        Binding(subject=str(s.principal_id), role="capture", scope=s)
        for s in (PRIMARY, COVER)
    )
    access = Access(runtime, "demo", (avery, blair, *people.values()), FixedRoles())

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                t: conn.exec_driver_sql(f"SELECT count(*) FROM {t}").scalar_one()
                for t in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    def count(
        lot: UUID, observed: str, at: datetime | None = None, by: Binding = avery
    ) -> UUID:
        line = dict(
            item_id=ITEM, lot_id=lot, observed=observed,
            unit_cost=dict(minor=100, currency="INR"),
        )  # fmt: skip
        body = CountRequest.model_validate({"counted_at": at or now(), "lines": [line]})
        done = record_count(access, by.subject, by, uuid4(), body, POLICY)
        case = done.result.count.lines[0].case_id
        assert case is not None
        return case

    def ask(case: UUID, by: Binding = avery, key: UUID | None = None) -> UUID:
        body = AdjustmentRequest(
            requested_at=now(), cause="breakage", evidence_ref="form/12"
        )
        done = request_adjustment(access, by.subject, by, key or uuid4(), case, body)
        return done.result.adjustment.adjustment_id

    def undo(adjustment: UUID, by: Binding = avery) -> UUID:
        body = ReversalRequest(
            requested_at=now(), cause="wrong_lot", evidence_ref="form/13"
        )
        done = request_reversal(access, by.subject, by, uuid4(), adjustment, body)
        return done.result.adjustment.adjustment_id

    def proof(target: UUID, by: Binding = casey, action: str | None = None) -> UUID:
        with scoped_transaction(runtime, by.scope) as conn:
            return issue_proof(
                conn, by.scope, action or "stock.adjustment.decide",
                f"adjustment/{target}", Evidence("mfa", now()),
            ).proof_id  # fmt: skip

    def decide(
        target: UUID,
        verdict: str = "approve",
        by: Binding = casey,
        given: UUID | None = None,
        key: UUID | None = None,
        at: datetime | None = None,
    ) -> Adjustment:
        body = DecisionRequest.model_validate(
            dict(
                decided_at=at or now(), verdict=verdict, reason="checked",
                proof_id=given or proof(target, by),
            )
        )  # fmt: skip
        done = decide_adjustment(access, by.subject, by, key or uuid4(), target, body)
        return done.result.adjustment

    def stock(lot: UUID) -> tuple[str, str | None]:
        items = read_availability(access, avery.subject, avery).items
        (row,) = [r for item in items for r in item.lots if r.lot_id == lot]
        return row.status, row.on_hand

    def holds(lot: UUID, status: str, on_hand: str) -> None:
        assert stock(lot) == (status, on_hand), stock(lot)

    def arrives(lot: UUID, undo: bool = False) -> None:
        """A movement from an hour ago that nobody had recorded until now."""
        with admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")
            if undo:
                run(
                    "DELETE FROM stock_movement WHERE lot_id=%s AND qty_signed=2",
                    (lot,),
                )
                return
            run(
                """INSERT INTO stock_movement (operator_id,site_id,entity_id,line,kind,
                       lot_id,qty_signed,source_ref,created_at,actor_id)
                   VALUES (%s,%s,%s,1,'receipt',%s,2,%s,now()-interval '1 hour',%s)""",
                (
                    PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id, lot,
                    uuid4(), PRIMARY.principal_id,
                ),
            )  # fmt: skip

    def is_open(case: UUID) -> bool:
        found = read_cases(access, avery.subject, avery).cases
        return case in {c.case_id for c in found}

    posted = dict(
        adjustment_decision=1, movement_link=1, stock_movement=1, observation=1,
        command_receipt=1, event_outbox=1,
    )  # fmt: skip
    evidence = dict(observation=1, command_receipt=1, event_outbox=1)

    # 128 were counted where the records say 140. The lot is not usable until
    # somebody independent has decided.
    case = count(LOTS[0], "128")
    holds(LOTS[0], "unknown", "140")
    assert is_open(case)

    def moment() -> datetime:
        with admin.connect() as conn:
            found: datetime = conn.exec_driver_sql(
                "SELECT clock_timestamp()"
            ).scalar_one()
        return found

    def was_open(cutoff: datetime) -> bool:
        """What a report for that time says, however late somebody reads it."""
        with scoped_transaction(runtime, avery.scope) as conn:
            return case in {c.case_id for c in cases_at(conn, cutoff)}

    counted = moment()
    before, key = counts(), uuid4()
    first = ask(case, key=key)
    assert first == key
    grew(before, adjustment=1, **evidence)
    refused("already_requested", lambda: ask(case, blair))
    holds(LOTS[0], "unknown", "140")

    # Not the person who asked, in no role, and nobody who can act for them.
    refused("not_independent", lambda: decide(first, by=own))
    refused("not_independent", lambda: decide(first, by=delegate))
    try:
        decide(first, by=avery)
    except PermissionError:
        pass
    else:
        raise AssertionError("Expected denial")
    # The proof belongs to this decision, this person and this adjustment.
    for wrong in (
        uuid4(),
        proof(uuid4()),
        proof(first, own),
        proof(first, action="loop.release"),
    ):
        refused("step_up_required", partial(decide, first, given=wrong))
    # A decision is made now. It cannot be dated back or ahead.
    for wrong_time in (timedelta(days=-1), timedelta(hours=1)):
        refused(
            "not_now",
            partial(decide, first, at=now() + wrong_time),
        )
    grew(before, adjustment=1, **evidence)

    # Four checkers' screens decide at once. The answer to the winner is lost.
    before = counts()

    def race(n: int) -> str:
        try:
            decide(first, "approve" if n % 2 else "reject")
        except Refused as error:
            return error.code
        return "won"

    given, key, at = proof(first), uuid4(), now()
    done = decide(first, given=given, key=key, at=at)
    with ThreadPoolExecutor(4) as pool:
        assert set(pool.map(race, range(4))) == {"already_decided"}
    again = decide(first, given=given, key=key, at=at)
    assert again == done and (done.state, done.delta) == ("posted", "-12")
    grew(before, **posted)
    holds(LOTS[0], "usable", "128")
    assert not is_open(case)
    corrected = moment()
    assert was_open(counted) and not was_open(corrected)
    refused("already_requested", lambda: ask(case))

    # Whoever comes back later still finds what can be taken back, and what it is.
    def reversible() -> list[UUID]:
        found = read_adjustments(access, casey.subject, casey, reversible=True)
        return [one.adjustment_id for one in found.adjustments]

    assert first in reversible()
    [shown] = read_adjustments(access, casey.subject, casey, case).adjustments
    with admin.connect() as conn:
        named = conn.exec_driver_sql(f"""SELECT t.lot_code, i.code, i.base_unit,
            (SELECT l.snapshot_id FROM count_line l JOIN variance_case c
             ON c.line_id = l.id WHERE c.id = '{case}')
            FROM stock_lot t JOIN stock_item i ON i.id = t.item_id
            WHERE t.id = '{LOTS[0]}'""").one()
    assert tuple(named) == (
        shown.lot_code,
        shown.item_code,
        shown.base_unit,
        shown.count_id,
    )

    # A correction of the correction is a new movement, once.
    sent_back = undo(first)
    assert first not in reversible()
    assert decide(sent_back, "return").state == "returned"
    # A returned reversal can be asked for again.
    assert first in reversible()
    before = counts()
    back = undo(first)
    refused("already_requested", lambda: undo(first))
    refused("not_independent", lambda: decide(back, by=own))
    reversed_ = decide(back)
    assert (reversed_.delta, reversed_.reverses_id) == ("12", first)
    refused("not_reversible", lambda: undo(first))
    refused("not_reversible", lambda: undo(back))
    assert not {first, back} & set(reversible())
    grew(before, adjustment=1, adjustment_decision=1, movement_link=1,
         stock_movement=1, observation=2, command_receipt=2, event_outbox=2)  # fmt: skip
    holds(LOTS[0], "unknown", "140")
    assert is_open(case)
    assert [was_open(t) for t in (counted, corrected, moment())] == [True, False, True]
    # The difference is still there, so it can be asked for again.
    third = ask(case)
    assert decide(third).revision == 4
    holds(LOTS[0], "usable", "128")

    # Returned with a question, asked again, and then rejected.
    case = count(LOTS[1], "150")
    before = counts()
    second = ask(case)
    assert decide(second, "return").state == "returned"
    refused("already_decided", lambda: decide(second))
    better = ask(case, blair)
    assert decide(better, "reject").state == "rejected"
    grew(before, adjustment=2, adjustment_decision=2, observation=4,
         command_receipt=4, event_outbox=4)  # fmt: skip
    holds(LOTS[1], "unknown", "140")
    assert is_open(case)
    seen = read_adjustments(access, casey.subject, casey, case_id=case).adjustments
    assert [(a.revision, a.state, a.requested_by) for a in seen] == [
        (1, "returned", PRIMARY.principal_id),
        (2, "rejected", BLAIR),
    ]
    assert [a.decision.verdict for a in seen if a.decision] == ["return", "reject"]
    refused("not_reversible", lambda: undo(second))

    # Real races, each on a fresh request.
    for lot in LOTS[2:4]:
        target = ask(count(lot, "139"))
        before = counts()
        with ThreadPoolExecutor(4) as pool:
            outcomes = sorted(pool.map(lambda _: race_on(decide, target), range(4)))
        assert outcomes == ["already_decided"] * 3 + ["won"], outcomes
        grew(before, **posted)
        holds(lot, "usable", "139")

    # The same shelf counted twice is one difference, not two.
    cutoff = now()
    old = ask(count(LOTS[4], "130", cutoff))
    newer = count(LOTS[4], "130")
    refused("superseded", lambda: decide(old))
    assert decide(old, "reject").state == "rejected"
    decide(ask(newer))
    holds(LOTS[4], "usable", "130")
    # A count that arrives late, with a cutoff before the correction.
    refused("superseded", lambda: ask(count(LOTS[4], "130", cutoff)))

    # Whoever counted has decided enough, also when somebody else asked.
    asked = ask(count(LOTS[6], "139", by=people["counter"]))
    refused("not_independent", lambda: decide(asked))
    # Nor whoever asked, when somebody else counted.
    other = ask(count(LOTS[7], "139"), by=people["counter"])
    refused("not_independent", lambda: decide(other))

    # A movement from before the count that arrived afterwards may explain it.
    late = ask(count(LOTS[5], "139"))
    arrives(LOTS[5])
    refused("late_movement", lambda: decide(late))
    arrives(LOTS[5], undo=True)
    # After the correction it counts twice, so nobody knows the stock any more.
    arrives(LOTS[2])
    assert stock(LOTS[2])[0] == "unknown"
    arrives(LOTS[2], undo=True)
    holds(LOTS[2], "usable", "139")

    # Nobody writes around the decision, not even with the grants of the service.
    def direct(
        engine: Engine, statement: str, *states: str, scope: Scope = PRIMARY
    ) -> None:
        try:
            with engine.begin() as conn:
                for name, value in (
                    ("operator_id", scope.operator_id),
                    ("site_id", scope.site_id),
                    ("entity_id", scope.entity_id),
                    ("principal_id", scope.principal_id),
                    ("assignment_id", scope.assignment_id),
                ):
                    conn.exec_driver_sql(
                        "SELECT set_config(%s,%s,true)", (f"care.{name}", str(value))
                    )
                conn.exec_driver_sql(statement)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", None) in states, error
            return
        raise AssertionError("Expected denial: " + statement)

    movement = f"""INSERT INTO stock_movement (operator_id,site_id,entity_id,event_id,
        line,kind,lot_id,qty_signed,source_ref,actor_id)
        SELECT operator_id,site_id,entity_id,id,1,'adjustment',lot_id,delta,id,
               '{PRIMARY.principal_id}' FROM adjustment WHERE id='{late}'"""
    direct(runtime, movement, "23514")
    direct(runtime, "UPDATE adjustment SET state='posted'", "42501")
    direct(runtime, "UPDATE variance_case SET state='closed'", "42501")
    direct(
        runtime,
        f"SELECT decide_adjustment('{uuid4()}','{late}','approve','{uuid4()}','x')",
        "42501",
    )
    # A checker without the second factor, past the service.
    direct(
        runtime,
        f"SELECT decide_adjustment('{uuid4()}','{late}','approve','{uuid4()}','x')",
        "DC016",
        scope=casey.scope,
    )
    for statement in (
        "UPDATE adjustment SET delta=1",
        "DELETE FROM adjustment",
        "UPDATE adjustment_decision SET reason='x'",
        "DELETE FROM movement_link",
        "UPDATE variance_case SET delta=1",
    ):
        direct(admin, statement, "23514", "55000")
    print("Verified independent stock decisions and reversals on PostgreSQL.")


def race_on(decide: Callable[[UUID], Any], target: UUID) -> str:
    try:
        decide(target)
    except Refused as error:
        return error.code
    return "won"
