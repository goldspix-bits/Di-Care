"""Approve reuse, test and discard dialyzers, and refuse any other reuse."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.contracts import FinishRequest, SessionView, StartRequest
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    commit_roster,
    finish_session,
    read_roster,
    start_session,
)
from app.stock.availability.service import read_availability
from app.stock.catalogue.service import Catalogue
from app.stock.conflicts.service import read_disputes, submit_claim
from app.stock.issue.contracts import SerialView, UseRequest
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import read_serial, record_use
from app.stock.reuse.contracts import (
    DiscardRequest,
    ReleaseTest,
    ReuseDecision,
    ReuseEnd,
    ReusePolicyRequest,
)
from app.stock.reuse.service import (
    check_dialyzer,
    decide_policy,
    discard,
    read_policies,
    record_test,
    request_policy,
)
from tools.ci.services.identity import PRIMARY, SITE, X, denied

GRANTS = """
    GRANT SELECT, INSERT ON public.reuse_policy, public.reuse_release,
        public.serial_discard TO scope_reader;
    GRANT SELECT ON public.reuse_decision TO scope_reader;
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON public.step_up_proof TO scope_reader;
    GRANT EXECUTE ON FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text)
        TO scope_reader
"""
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2026, 9, 7)
FAR = date(2099, 1, 1)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    run = uuid4().hex[:6].upper()
    station, loop, other_person = uuid4(), uuid4(), uuid4()

    def held(role: str, person: UUID = PRIMARY.principal_id) -> Binding:
        scope = Scope(PRIMARY.operator_id, person, PRIMARY.site_id, PRIMARY.entity_id,
                      uuid4())  # fmt: skip
        return Binding(subject=str(person), role=role, scope=scope)

    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    manager, stores, director, self_director = (
        held("manager"),
        held("warehouse"),
        held("medical", other_person),
        held("medical"),
    )
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        conn.exec_driver_sql(
            "INSERT INTO principal (operator_id, id, issuer, subject)"
            " VALUES (%s,%s,'demo',%s)",
            (PRIMARY.operator_id, other_person, str(other_person)),
        )
        for binding in (manager, stores, director, self_director):
            scope = binding.scope
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    scope.operator_id, scope.assignment_id, scope.principal_id,
                    scope.site_id, scope.entity_id, binding.role,
                ),
            )  # fmt: skip
        place = (PRIMARY.operator_id, SITE, X)
        conn.exec_driver_sql(
            """INSERT INTO centre_loop (operator_id, site_id, entity_id, loop_id, status,
                version, policy_id, released_at, release_until, confirmed_version,
                confirmed_at, confirmed_until)
               VALUES (%s,%s,%s,%s,'released',1,%s,now(),now()+interval '1 hour',1,
                now(),now()+interval '1 hour')""",
            (*place, loop, uuid4()),
        )
        conn.exec_driver_sql(
            """INSERT INTO centre_station (operator_id, site_id, entity_id, station_id,
                loop_id) VALUES (%s,%s,%s,%s,%s)""",
            (*place, station, loop),
        )
    access = Access(
        runtime,
        "demo",
        (nurse, manager, director, self_director),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    who = (access, nurse.subject, nurse)
    stock = LedgerStock()

    def now() -> datetime:
        return datetime.now(UTC)

    catalogue = Catalogue(runtime)
    item, tubing, recipe = uuid4(), uuid4(), uuid4()
    lots = {item: uuid4(), tubing: uuid4()}
    receipts = {}
    for n, (made, quantity) in enumerate({item: "20", tubing: "50"}.items()):
        unit, receipt, line, receipts[made] = uuid4(), uuid4(), uuid4(), uuid4()
        catalogue.add_item(PRIMARY, made, f"REUSE-{run}-{n}", "each")
        catalogue.add_conversion(PRIMARY, unit, made, 1, "each", "1")
        catalogue.receive(
            PRIMARY, receipt, "supplier", f"REUSE-{run}-{n}", line, made, unit, quantity,
            lots[made], f"REUSE-{run}-{n}", FAR, receipts[made],
        )  # fmt: skip
    catalogue.add_recipe(PRIMARY, recipe, f"REUSE-{run}", 1, [(uuid4(), tubing, "1")])

    def label(name: str, uses: int = 1) -> str:
        serial = f"{run}-{name}"
        catalogue.issue_label(
            stores.scope, uuid4(), serial, "OPERATOR", uses, "WAREHOUSE", lots[item],
            receipts[item],
        )  # fmt: skip
        return serial

    names = [f"{run}-{n:02}" for n in range(16)]
    content = (
        HEADER
        + "".join(
            f"{name},{SITE},{DAY},AM,P-{run}-{'B' if n == 15 else 'A'},HD,PAYER\n"
            for n, name in enumerate(names)
        )
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now())
    booked = {
        s.source_booking_id: s
        for s in read_roster(*who, DAY).sessions
        if s.source_booking_id in names
    }
    left = iter(names[:15])
    stranger = booked[names[15]]

    def begin() -> SessionView:
        return start_session(
            *who, uuid4(), booked[next(left)].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=station, loop_id=loop, loop_version=1,
                patient_confirmed=True,
            ),
        ).result.session  # fmt: skip

    def body(serial: str) -> UseRequest:
        return UseRequest.model_validate(
            {
                "occurred_at": now(),
                "serial": serial,
                "serial_version": look(serial).version,
                "capture": "barcode",
                "kit": {
                    "recipe_id": recipe,
                    "components": [
                        dict(line_id=uuid4(), lot_id=lots[tubing], quantity="1")
                    ],
                },
            }
        )

    def look(serial: str) -> SerialView:
        return read_serial(*who, serial)

    def use(serial: str, session: SessionView | None = None) -> SessionView:
        session = session or begin()
        return record_use(
            *who, uuid4(), session.session_id, session.version, body(serial)
        ).result.session

    def end(session: SessionView) -> None:
        finish_session(
            *who, uuid4(), session.session_id, session.version,
            FinishRequest(occurred_at=now(), outcome="completed"), stock,
        )  # fmt: skip

    def treat(serial: str) -> None:
        end(use(serial))

    def tested(serial: str, volume: int = 95, **changes: Any) -> SerialView:
        seen: dict[str, Any] = dict(
            tested_at=now(), volume_pct=volume, leak_passed=True,
            disinfectant_clear=True, label_readable=True, evidence_ref=f"FORM/{run}",
        )  # fmt: skip
        request = ReleaseTest(**{**seen, **changes})
        return record_test(*who, uuid4(), serial, request)[0].serial

    def drop(serial: str) -> SerialView:
        request = DiscardRequest(discarded_at=now(), reason="suspect")
        return discard(*who, uuid4(), serial, request)[0].serial

    def ask(uses: int = 3, by: Binding = manager, volume: int = 80) -> UUID:
        request = ReusePolicyRequest(
            requested_at=now(), item_id=item, max_uses=uses, min_volume_pct=volume,
            evidence_ref=f"IFU/{run}", reason="maker_permits",
        )  # fmt: skip
        return request_policy(access, by.subject, by, uuid4(), request)[
            0
        ].policy.policy_id

    def decide(
        target: UUID, by: Binding = director,
        verdict: Literal["approve", "reject"] = "approve", given: UUID | None = None,
    ) -> str:  # fmt: skip
        if given is None:
            with scoped_transaction(runtime, by.scope) as conn:
                given = issue_proof(
                    conn, by.scope, "reuse.decide", f"reuse/{target}",
                    Evidence("mfa", now()),
                ).proof_id  # fmt: skip
        request = ReuseDecision(
            decided_at=now(), verdict=verdict, reason="reviewed", proof_id=given
        )
        done, _ = decide_policy(access, by.subject, by, uuid4(), target, request)
        return done.policy.state

    def stop(target: UUID, by: Binding = director) -> str:
        request = ReuseEnd(ended_at=now(), reason="recall")
        done, _ = decide_policy(access, by.subject, by, uuid4(), target, request)
        return done.policy.state

    def on_hand() -> str | None:
        found = read_availability(*who, None).items
        (mine,) = (i for i in found if i.item_id == item)
        return mine.lots[0].on_hand

    def problem(serial: str, session: SessionView | None = None) -> str | None:
        chosen = session or booked[names[14]]
        return check_dialyzer(*who, chosen.session_id, serial).problem

    # Without a policy, a label allows one use, and a higher limit does not help.
    once, loose = label("ONCE"), label("LOOSE", 3)
    assert problem(once) is None
    treat(once)
    assert (look(once).state, problem(once)) == ("EXHAUSTED", "uses_exhausted")
    treat(loose)
    assert (look(loose).detail, problem(loose)) == ("UNTESTED", "release_missing")
    refused("reuse_not_approved", lambda: tested(loose))

    # Two people approve reuse, and the second one is the medical director.
    with denied():
        ask(by=nurse)
    wanted = ask()
    refused("unknown_item", lambda: request_policy(
        access, manager.subject, manager, uuid4(),
        ReusePolicyRequest(requested_at=now(), item_id=uuid4(), max_uses=2,
                           evidence_ref="X", reason="x"),
    ))  # fmt: skip
    with denied():
        decide(wanted, by=manager)
    refused("not_independent", lambda: decide(wanted, by=self_director))
    refused("step_up_required", lambda: decide(wanted, given=uuid4()))
    refused("already_decided", lambda: stop(wanted))
    early = label("EARLY")
    assert look(early).max_uses == 1
    assert decide(wanted) == "in_force"
    refused("already_decided", lambda: decide(wanted, verdict="reject"))

    # A new label takes the approved limit. Each reuse needs its own test.
    many = label("MANY")
    assert look(many).max_uses == 3
    refused("no_test_due", lambda: tested(many))
    running = use(many)
    refused("no_test_due", lambda: tested(many))
    assert problem(many) == "serial_in_use"
    end(running)
    waiting = begin()
    refused("release_missing", lambda: use(many, waiting))
    before = on_hand()
    ready = tested(many)
    assert (ready.state, ready.uses, problem(many)) == ("AVAILABLE", 1, None)
    assert problem(many, stranger) == "wrong_patient"
    refused("no_test_due", lambda: tested(many))
    end(use(many, waiting))
    assert (look(many).detail, on_hand()) == ("UNTESTED", before)

    # The server judges the test. A failed one discards the dialyzer for good.
    assert tested(many, 79).state == "DISCARDED"
    refused("already_discarded", lambda: drop(many))
    assert (problem(many), on_hand()) == ("serial_unavailable", before)
    leaky = label("LEAKY")
    treat(leaky)
    assert tested(leaky, leak_passed=False).state == "DISCARDED"

    # A stricter policy, or none, also stops a unit that was released before it.
    strict = label("STRICT")
    treat(strict)
    tested(strict, 85)
    assert problem(strict) is None
    second = ask(uses=5, volume=90)
    decide(second)
    states = {p.policy_id: p.state for p in read_policies(*who).policies}
    assert (states[wanted], states[second]) == ("replaced", "in_force")
    assert problem(strict) == "release_missing"
    session = begin()
    refused("reuse_not_approved", lambda: use(strict, session))
    with denied():
        stop(second, by=manager)
    assert stop(second) == "ended"
    assert problem(strict) == "reuse_not_approved"
    assert look(label("LATER")).max_uses == 1

    # What was done anyway is kept as a claim, and the unit is held.
    claimed = submit_claim(*who, uuid4(), session.session_id, body(strict)).result
    assert (claimed.decision, claimed.reason) == ("contested", "reuse_not_approved")
    assert look(strict).state == "HELD"

    # Anybody in the care team discards at any time. Unused stock leaves the count once.
    def disputed() -> list[bool]:
        found = read_disputes(*who).disputes
        return [d.discarded for d in found if d.dispute_id == claimed.dispute_id]

    assert disputed() == [False]
    assert (drop(strict).state, drop(once).state) == ("DISCARDED", "DISCARDED")
    # The reports still compete, so the dispute stays on record.
    assert disputed() == [True]
    before = on_hand()
    assert before is not None
    assert drop(early).state == "DISCARDED"
    assert on_hand() == str(int(before) - 1)
    during = label("DURING")
    running = use(during)
    assert drop(during).state == "DISCARDED"
    end(running)

    def race(_: int) -> str:
        try:
            drop(contested)
        except Refused as error:
            return error.code
        return "discarded"

    contested = label("RACE")
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, range(2))) == ["already_discarded", "discarded"]

    for table in ("reuse_policy", "reuse_decision", "reuse_release", "serial_discard"):
        with admin.connect() as conn, denied("55000"):
            conn.exec_driver_sql(f"DELETE FROM {table}")
    with scoped_transaction(runtime, director.scope) as conn, denied("42501"):
        conn.exec_driver_sql(
            """INSERT INTO reuse_decision (operator_id, site_id, entity_id, id, policy_id,
                   verdict, reason, actor_id)
               SELECT operator_id, site_id, entity_id, id, policy_id, 'end', reason, actor_id
               FROM reuse_decision LIMIT 1"""
        )
    print("Verified approved reuse, tests after cleaning, and discards.")
