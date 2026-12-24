"""Count the first stock, have it signed by somebody else, and post it once."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused
from app.stock.availability.service import read_availability
from app.stock.opening.contracts import (
    SOURCE,
    OpeningCountRequest,
    OpeningPost,
    OpeningSignature,
)
from app.stock.opening.service import post_count, read_counts, record_count, sign_count
from app.stock.receiving.contracts import (
    AddItemRequest,
    PackUnit,
    ReceivedLine,
    ReceiveGoodsRequest,
)
from app.stock.receiving.service import add_item, read_items, receive_goods
from tools.ci.services.identity import BLAIR, PRIMARY, denied

GRANTS = """
    GRANT SELECT, INSERT ON public.opening_count, public.opening_signature
        TO scope_reader;
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON public.step_up_proof TO scope_reader
"""
FAR = date(2099, 1, 1)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    def binding(person: UUID, role: str) -> Binding:
        scope = Scope(
            PRIMARY.operator_id, person, PRIMARY.site_id, PRIMARY.entity_id, uuid4()
        )
        return Binding(subject=str(person), role=role, scope=scope)

    counter = binding(PRIMARY.principal_id, "warehouse")
    lead, also_lead = (
        binding(person, "manager") for person in (uuid4(), PRIMARY.principal_id)
    )
    # Blair covers a shift for the person who counted.
    cover = binding(BLAIR, "manager")
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        conn.exec_driver_sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (PRIMARY.operator_id, lead.scope.principal_id, lead.subject),
        )
        for held in (counter, lead, also_lead, cover):
            scope = held.scope
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    scope.operator_id, scope.assignment_id, scope.principal_id,
                    scope.site_id, scope.entity_id, held.role,
                ),
            )  # fmt: skip
    access = Access(runtime, "demo", (counter, lead, also_lead, cover), FixedRoles())
    code = f"OPEN-{uuid4().hex[:8]}".upper()

    def now() -> datetime:
        return datetime.now(UTC)

    made = add_item(
        access, counter.subject, counter, uuid4(),
        AddItemRequest(
            added_at=now(), code=code, base_unit="each",
            packs=(PackUnit(name="carton", factor="12"),),
        ),
    ).result.id  # fmt: skip
    (item,) = (
        i
        for i in read_items(access, counter.subject, counter).items
        if i.item_id == made
    )
    units = {unit.name: unit.conversion_id for unit in item.units}

    def line(quantity: str, lot: str, unit: str = "each", **more: Any) -> ReceivedLine:
        fields: dict[str, Any] = dict(
            item_id=made, conversion_id=units[unit], quantity=quantity, lot_code=lot,
            expiry=FAR, **more,
        )  # fmt: skip
        return ReceivedLine(**fields)

    def count(*lines: ReceivedLine) -> UUID:
        request = OpeningCountRequest(counted_at=now(), lines=lines)
        result, _ = record_count(access, counter.subject, counter, uuid4(), request)
        assert result.count.state == "open"
        return result.count.count_id

    def proof(by: Binding, count_id: UUID, action: str = "stock.opening.sign") -> UUID:
        with scoped_transaction(runtime, by.scope) as conn:
            return issue_proof(
                conn, by.scope, action, f"opening/{count_id}",
                Evidence(authenticated_at=now(), acr="mfa"),
            ).proof_id  # fmt: skip

    def sign(
        count_id: UUID, by: Binding = lead, verdict: Literal["sign", "return"] = "sign",
        with_proof: UUID | None = None, key: UUID | None = None,
    ) -> str:  # fmt: skip
        request = OpeningSignature(
            signed_at=now(), verdict=verdict, reason="checked_together",
            proof_id=with_proof or proof(by, count_id),
        )  # fmt: skip
        result, _ = sign_count(
            access, by.subject, by, key or uuid4(), count_id, request
        )
        return result.count.state

    def post(count_id: UUID, key: UUID | None = None, by: Binding = counter) -> str:
        result, _ = post_count(
            access,
            by.subject,
            by,
            key or uuid4(),
            count_id,
            OpeningPost(posted_at=now()),
        )
        return result.count.state

    def on_hand() -> dict[str, str | None]:
        found = read_availability(access, counter.subject, counter, None)
        (stock,) = (i for i in found.items if i.item_id == made)
        return {lot.lot_code: lot.on_hand for lot in stock.lots}

    labels = tuple(f"{code}-{n}" for n in range(3))
    first = count(
        line("2", "L1", "carton"), line("5", "L1"), line("3", "L2", serials=labels)
    )
    # A saved count is not stock, and nobody can post it before it is signed.
    assert on_hand() == {}
    refused("not_signed", lambda: post(first))
    # The person who counted cannot sign, even as a manager. Another proof is no use.
    refused("not_independent", lambda: sign(first, also_lead))
    refused("not_independent", lambda: sign(first, cover))
    with denied():
        sign(first, counter)
    other = count(line("1", "L9"))
    refused("step_up_required", lambda: sign(first, with_proof=proof(lead, other)))
    assert sign(first) == "signed"
    refused("already_signed", lambda: sign(first))
    with denied():
        post(first, by=lead)

    # Two people press the button. The count becomes stock once.
    def attempt(_: int) -> str:
        try:
            return post(first)
        except Refused as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["already_received", "in_stock"]
    assert on_hand() == {"L1": "29", "L2": "3"}
    with admin.connect() as conn:
        found = conn.exec_driver_sql(
            """SELECT count(*), min(state), min(max_uses) FROM serial_unit
               WHERE serial = ANY(%s)""",
            (list(labels),),
        ).one()
    assert tuple(found) == (3, "AVAILABLE", 1)

    # A returned count never becomes stock. A lot with a history is never counted again.
    assert sign(other, verdict="return") == "returned"
    refused("not_signed", lambda: post(other))
    refused("lot_already_in_stock", lambda: count(line("4", "L1")))
    late = count(line("7", "L3"))
    sign(late)
    receive_goods(
        access, counter.subject, counter, uuid4(),
        ReceiveGoodsRequest(
            received_at=now(), source="Supplier", external_ref=code,
            lines=(line("1", "L3"),),
        ),
    )  # fmt: skip
    refused("lot_already_in_stock", lambda: post(late))
    assert on_hand()["L3"] == "1"
    refused("label_count_differs", lambda: count(line("2", "L4", serials=labels[:1])))

    # Neither the service nor a direct write can use the name without a signature.
    def reserved(source: str) -> None:
        receive_goods(
            access, counter.subject, counter, uuid4(),
            ReceiveGoodsRequest(
                received_at=now(), source=source, external_ref=str(other),
                lines=(line("1", "L5"),),
            ),
        )  # fmt: skip

    refused("source_reserved", lambda: reserved(" opening COUNT "))
    for source, reference in ((SOURCE, other), ("OPENING count ", first)):
        with denied("DC112"), scoped_transaction(runtime, counter.scope) as conn:
            conn.exec_driver_sql(
                """INSERT INTO goods_receipt (operator_id, site_id, entity_id, id, source,
                    external_ref, actor_id) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (
                    PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id, uuid4(),
                    source, str(reference), counter.scope.principal_id,
                ),
            )  # fmt: skip
    for table in ("opening_count", "opening_signature"):
        with denied("55000"), admin.begin() as conn:
            conn.exec_driver_sql(f"DELETE FROM {table}")
    states = {
        c.count_id: c.state for c in read_counts(access, lead.subject, lead).counts
    }
    assert (states[first], states[other], states[late]) == (
        "in_stock",
        "returned",
        "signed",
    )
    print("Verified opening counts, their signature and their single posting.")
