"""Change a rate with two people, under real grants, and keep past prices as they were."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.finance.comparison.terms import BillingTerm
from app.finance.contracts.pricing import (
    PostgresPrices,
    RateKey,
    RateUnavailable,
    ServiceDisposition,
)
from app.finance.rates.contracts import (
    RateDecisionRequest,
    RateEndRequest,
    RateExtra,
    RatePrice,
    RateRequest,
)
from app.finance.rates.service import (
    decide_rate,
    read_rates,
    request_change,
    request_rate,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import BLAIR, PRIMARY

DEV = UUID(int=138_050)
KEY = RateKey(
    setting="centre", payer="PAYER", contract="RATE-26", package="HD", service="HD-NEW"
)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> dict[str, Binding]:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.rate_change TO scope_reader;
            GRANT SELECT ON public.rate_decision, public.service_rate TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event)
                ON public.step_up_proof TO scope_reader;
            GRANT EXECUTE ON FUNCTION
                public.decide_rate(uuid, uuid, text, uuid, text) TO scope_reader
        """)
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject) VALUES (%s,%s,'demo',%s)",
            (owner[0], DEV, str(DEV)),
        )
        for n, (name, person, role) in enumerate(
            (
                ("clerk", PRIMARY.principal_id, "billing"),
                ("dev", DEV, "approver"),
                ("self", PRIMARY.principal_id, "approver"),
                ("nurse", BLAIR, "capture"),
            )
        ):
            grant = UUID(int=138_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            people[name] = Binding(
                subject=str(person), role=role,
                scope=Scope(owner[0], person, *owner[1:], grant),
            )  # fmt: skip
    return people


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin)
    clerk, dev = people["clerk"], people["dev"]
    access = Access(runtime, "demo", tuple(people.values()), FixedRoles())
    prices = PostgresPrices(access)
    with admin.connect() as conn:
        today: date = conn.exec_driver_sql("SELECT current_date").scalar_one()
    start = today - timedelta(days=100)

    def now() -> datetime:
        return datetime.now(UTC)

    def ask(by: Binding = clerk, **more: Any) -> UUID:
        body = RateRequest(
            requested_at=now(), disposition=ServiceDisposition.FIRST, currency="INR",
            source_ref="contract/26/p4", inclusions=("KIT",),
            extras=(RateExtra(code="NIGHT", amount_minor=20_000),),
            **{**KEY.model_dump(), "amount_minor": 300_000, "effective_from": start,
               **more},
        )  # fmt: skip
        return request_rate(
            access, by.subject, by, uuid4(), body
        ).result.change.change_id

    def change(rate: UUID, day: date, amount: int | None) -> UUID:
        given = dict(requested_at=now(), source_ref="letter/7", effective_from=day)
        body = (
            RateEndRequest.model_validate(given)
            if amount is None
            else RatePrice.model_validate({**given, "amount_minor": amount})
        )
        done = request_change(access, clerk.subject, clerk, uuid4(), rate, body)
        return done.result.change.change_id

    def decide(
        target: UUID,
        verdict: str = "approve",
        by: Binding = dev,
        proof_for: UUID | None = None,
    ) -> str:
        with scoped_transaction(runtime, by.scope) as conn:
            proof = issue_proof(
                conn, by.scope, "finance.rate.decide", f"rate/{proof_for or target}",
                Evidence("mfa", now()),
            )  # fmt: skip
        body = RateDecisionRequest(
            decided_at=now(), verdict=verdict, reason="checked_contract",  # type: ignore[arg-type]
            proof_id=proof.proof_id,
        )  # fmt: skip
        done = decide_rate(access, by.subject, by, uuid4(), target, body)
        return done.result.change.state

    def price(day: date) -> int | None:
        try:
            return prices.lookup(clerk.subject, clerk, KEY, day).amount_minor
        except RateUnavailable:
            return None

    def denied(call: Callable[[], object]) -> None:
        try:
            call()
        except PermissionError:
            return
        raise AssertionError("Expected a denial")

    # A request alone changes no price, and nobody approves their own.
    first = ask()
    assert price(today) is None
    term = BillingTerm(
        booked_service="HD", payer="PAYER", ownership="FIRST", setting="centre",
        contract="RATE-26", package="HD", service="HD-NEW", invoice_due_days=7,
    )  # fmt: skip
    board = read_rates(access, dev.subject, dev, (term,))
    assert [c.change_id for c in board.changes if c.state == "open"] == [first]
    assert [line.service for line in board.unpriced] == ["HD-NEW"]
    refused("not_independent", lambda: decide(first, by=people["self"]))
    refused("step_up_required", lambda: decide(first, proof_for=uuid4()))
    denied(lambda: decide(first, by=clerk))
    denied(lambda: ask(by=people["nurse"]))
    denied(lambda: ask(by=dev))
    assert decide(first) == "approved"
    refused("already_decided", lambda: decide(first))
    assert (price(start), price(today), price(start - timedelta(days=1))) == (
        300_000,
        300_000,
        None,
    )
    board = read_rates(access, clerk.subject, clerk, (term,))
    assert board.unpriced == ()
    (rate,) = [r for r in board.rates if r.rate_id == first]
    assert (rate.source_ref, rate.inclusions) == ("contract/26/p4", ("KIT",))
    assert [(e.code, e.amount_minor) for e in rate.extras] == [("NIGHT", 20_000)]

    # Two prices for one day are impossible, also when both were asked for in time.
    refused("rate_overlap", ask)
    late = today + timedelta(days=400)
    twice = [ask(effective_from=late, service="HD-TWO") for _ in range(2)]

    def race(target: UUID) -> str:
        try:
            return decide(target)
        except Refused as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, twice)) == ["approved", "rate_overlap"]

    # A new price starts today at the earliest, so that no past day changes.
    refused(
        "rate_already_used", lambda: change(first, today - timedelta(days=1), 310_000)
    )
    refused("not_found", lambda: change(uuid4(), today, 310_000))
    soon = today + timedelta(days=30)
    dearer = change(first, soon, 310_000)
    refused("already_requested", lambda: change(first, soon, 320_000))
    assert decide(dearer, "reject") == "rejected"
    assert price(soon) == 300_000
    dearer = change(first, soon, 310_000)
    assert decide(dearer) == "approved"
    assert (price(soon - timedelta(days=1)), price(soon)) == (300_000, 310_000)
    (now_rate,) = [
        r for r in read_rates(access, clerk.subject, clerk).rates if r.rate_id == dearer
    ]
    assert now_rate.package_version == 2

    # It ends without another price.
    over = soon + timedelta(days=30)
    assert decide(change(dearer, over, None)) == "approved"
    assert (price(over - timedelta(days=1)), price(over)) == (310_000, None)

    # The service itself can neither change a rate nor decide.
    for engine, statement in (
        (runtime, "UPDATE service_rate SET amount_minor = 1"),
        (runtime, "INSERT INTO rate_decision SELECT * FROM rate_decision"),
        (runtime, "UPDATE rate_change SET state = 'approved'"),
        (admin, "UPDATE service_rate SET amount_minor = 1"),
        (admin, "UPDATE service_rate SET effective_until = NULL"),
        (admin, "DELETE FROM service_rate"),
        (admin, "DELETE FROM rate_change"),
        (admin, "UPDATE rate_decision SET reason = 'other'"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    print(
        "Verified a rate, its new price and its end, each approved by a second person."
    )
