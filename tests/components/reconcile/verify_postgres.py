"""Follow one lot from receipt to reversal beside an independent tally.

The tally knows only what this proof asked for. It never reads the ledger.
"""

import json
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.availability.contracts import SendRequest
from app.stock.availability.service import read_availability, send_transfer
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountRequest, CountView
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import read_cases, read_count, record_count
from app.stock.decisions.contracts import (
    Adjustment,
    AdjustmentRequest,
    DecisionRequest,
    ReversalRequest,
)
from app.stock.decisions.service import (
    decide_adjustment,
    request_adjustment,
    request_reversal,
)
from tools.ci.services.identity import PRIMARY
from tools.replay.stock import replay

ITEM = UUID(int=160_000)
LOT, LATE = UUID(int=160_010), UUID(int=160_011)
CHECKER = UUID(int=160_050)
OWNER = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
POLICY = VariancePolicy(value_threshold_minor=200_000, currency="INR")
COST_INR = 450
STOCK_TABLES = (
    "stock_movement", "count_snapshot", "snapshot_movement", "count_line",
    "variance_case", "variance_reason", "adjustment", "adjustment_decision",
    "movement_link", "stock_lot", "stock_item", "observation",
)  # fmt: skip


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine, runtime: Engine) -> tuple[Binding, Binding]:
    """The checker, and the person who counts in a checker's role."""
    people = []
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""
            GRANT SELECT, INSERT ON public.adjustment, public.transfer_leg TO scope_reader;
            GRANT SELECT ON public.adjustment_decision, public.movement_link,
                public.variance_reason, public.lot_availability TO scope_reader;
            GRANT SELECT, INSERT, UPDATE (consumed_event)
                ON public.step_up_proof TO scope_reader;
            GRANT EXECUTE ON FUNCTION
                public.decide_adjustment(uuid, uuid, text, uuid, text) TO scope_reader
        """)
        run(
            "INSERT INTO principal (operator_id,id,issuer,subject) VALUES (%s,%s,'demo',%s)",
            (OWNER[0], CHECKER, str(CHECKER)),
        )
        for n, person in enumerate((CHECKER, PRIMARY.principal_id)):
            grant = UUID(int=160_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'checker','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (OWNER[0], grant, person, *OWNER[1:]),
            )
            scope = Scope(OWNER[0], person, *OWNER[1:], grant)
            people.append(Binding(subject=str(person), role="checker", scope=scope))
    catalogue = Catalogue(runtime)
    catalogue.add_item(PRIMARY, ITEM, "DEMO-KIT", "each")
    catalogue.add_conversion(PRIMARY, UUID(int=160_100), ITEM, 1, "each", "1")
    return people[0], people[1]


def verify(admin: Engine, runtime: Engine) -> None:
    checker, myself = seed(admin, runtime)
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    access = Access(runtime, "demo", (nurse, checker, myself), FixedRoles())
    me = (access, nurse.subject, nurse)
    tally: Counter[UUID] = Counter()

    def now() -> datetime:
        return datetime.now(UTC)

    def fingerprint() -> dict[str, str]:
        """Every row of every stock table, whoever wrote it."""
        with admin.connect() as conn:
            return {
                table: conn.exec_driver_sql(
                    f"SELECT md5(string_agg(t::text, '|' ORDER BY t::text)) FROM {table} t"
                ).scalar_one()
                for table in STOCK_TABLES
            }

    def agree() -> None:
        """The tally, the raw movements and the stock page say the same."""
        with admin.connect() as conn:
            moved = {
                row.lot_id: row.total
                for row in conn.exec_driver_sql(
                    "SELECT lot_id, sum(qty_signed) AS total FROM stock_movement"
                    " WHERE lot_id IN (%s,%s) GROUP BY lot_id",
                    (LOT, LATE),
                )
            }
        assert moved == tally, (moved, tally)
        shown = {
            row.lot_id: Decimal(row.on_hand or "0")
            for item in read_availability(*me).items
            if item.item_id == ITEM
            for row in item.lots
        }
        assert shown == tally, (shown, tally)

    def receive(lot: UUID, quantity: int) -> None:
        n = lot.int - LOT.int
        Catalogue(runtime).receive(
            PRIMARY, UUID(int=160_200 + n), "supplier", f"RECON-{n}",
            UUID(int=160_300 + n), ITEM, UUID(int=160_100), str(quantity), lot,
            f"RECON-{n}", date(2099, 1, 1), UUID(int=160_400 + n),
        )  # fmt: skip
        tally[lot] += quantity

    def send(lot: UUID, quantity: int, at: datetime) -> None:
        body = SendRequest(
            sent_at=at, lot_id=lot, quantity=str(quantity),
            to_site_id=PRIMARY.site_id, to_entity_id=None,
        )  # fmt: skip
        send_transfer(*me, uuid4(), body)
        tally[lot] -= quantity

    def count(lot: UUID, observed: int) -> CountView:
        cost = dict(minor=COST_INR * 100, currency="INR")
        line = dict(item_id=ITEM, lot_id=lot, observed=str(observed), unit_cost=cost)
        body = CountRequest.model_validate({"counted_at": now(), "lines": [line]})
        return record_count(*me, uuid4(), body, POLICY).result.count

    def decide(target: UUID, by: Binding, key: UUID, at: datetime) -> Adjustment:
        with scoped_transaction(runtime, by.scope) as conn:
            proof = issue_proof(
                conn, by.scope, "stock.adjustment.decide", f"adjustment/{target}",
                Evidence("mfa", now()),
            )  # fmt: skip
        body = DecisionRequest(
            decided_at=at, verdict="approve", reason="checked", proof_id=proof.proof_id
        )
        done = decide_adjustment(access, by.subject, by, key, target, body)
        return done.result.adjustment

    # 152 came in and 12 went to the other shelf. 128 are counted, not 140.
    receive(LOT, 152)
    send(LOT, 12, now())
    agree()
    counted = count(LOT, 128)
    (line,) = counted.lines
    assert (line.expected, line.delta, line.movements) == ("140", "-12", 2)
    assert line.case_id is not None
    (case,) = (c for c in read_cases(*me).cases if c.case_id == line.case_id)

    # The same facts as old history give the same difference and triggers, and
    # touch nothing, although site, item and quantities look like live ones.
    day = now().date().isoformat()
    history = {
        "count_id": "old", "site": str(PRIMARY.site_id), "item": "DEMO-KIT",
        "date": day, "opening": 152, "receipts": 0, "issued": 12, "counted": 128,
        "unit_cost_inr": COST_INR, "cause": "count",
    }  # fmt: skip
    booking = {
        "booking_id": "old", "site": history["site"], "date": day, "kit_units": 12,
    }  # fmt: skip
    before = fingerprint()
    (old,) = replay([json.dumps(history)], [json.dumps(booking)], 2000)
    assert (str(old["signed_variance"]), tuple(old["triggers"])) == (
        line.delta,
        case.reasons,
    )
    assert case.reasons == ("quantity", "value")
    assert fingerprint() == before
    agree()

    # Asking moves nothing. Whoever counted cannot approve, in no role.
    asked = AdjustmentRequest(requested_at=now(), cause="count", evidence_ref="form/1")
    first = request_adjustment(*me, uuid4(), line.case_id, asked)
    target = first.result.adjustment.adjustment_id
    refused("not_independent", lambda: decide(target, myself, uuid4(), now()))
    agree()

    # Somebody else does, and the answer gets lost. Asking twice moves it once.
    key, at = uuid4(), now()
    done = decide(target, checker, key, at)
    tally[LOT] -= 12
    agree()
    assert done.delta == "-12" and tally[LOT] == 128
    refused("already_decided", lambda: decide(target, checker, uuid4(), now()))
    agree()

    # The reversal is one more movement, not a deletion.
    undo = ReversalRequest(requested_at=now(), cause="recount", evidence_ref="form/2")
    back = request_reversal(*me, uuid4(), target, undo)
    agree()
    decide(back.result.adjustment.adjustment_id, checker, uuid4(), now())
    tally[LOT] += 12
    agree()
    with admin.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT qty_signed FROM stock_movement WHERE lot_id = %s ORDER BY created_at",
            (LOT,),
        )
        assert [int(row.qty_signed) for row in rows] == [152, -12, -12, 12]

    # Three units left before a count that still says 20. They are entered later.
    receive(LATE, 20)
    left = now()
    original = count(LATE, 20)
    assert (original.lines[0].delta, original.lines[0].late_movements) == ("0", 0)
    send(LATE, 3, left)
    agree()
    again = read_count(*me, original.count_id)
    assert again.source_version == original.source_version
    assert again.lines == (original.lines[0].model_copy(update={"late_movements": 1}),)
    revised = count(LATE, 17)
    assert (revised.lines[0].delta, revised.lines[0].case_id) == ("0", None)
    assert read_count(*me, original.count_id) == again
    agree()
    print("Verified stock movements, counts and history beside an independent tally.")
