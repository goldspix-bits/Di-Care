"""Rules that have to look at the present: a sent unit, a device put away, a day here."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.assist.gateway import StandIn, dot, hide
from app.assist.photos.contracts import PhotoReviewRequest
from app.assist.photos.service import read_photo, review_photo
from app.finance.rates.contracts import (
    RateDecisionRequest,
    RateEndRequest,
    RateRequest,
)
from app.finance.rates.service import (
    decide_rate,
    read_rates,
    request_change,
    request_rate,
)
from app.hardware import contracts as hw
from app.hardware.service import Step, board, change
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from app.stock.availability.service import read_availability
from app.stock.receiving.contracts import (
    AddItemRequest,
    ReceivedLine,
    ReceiveGoodsRequest,
)
from app.stock.receiving.service import add_item, read_items, receive_goods
from app.stock.reuse.contracts import DiscardRequest
from app.stock.reuse.service import discard
from app.stock.shipments.contracts import ShipmentRequest
from app.stock.shipments.service import send
from app.stock.warehouse.contracts import ReprintRequest
from app.stock.warehouse.service import reprint
from tools.ci.services.identity import PRIMARY, SITE


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def now() -> datetime:
    return datetime.now(UTC)


def verify(admin: Engine, runtime: Engine) -> None:
    run, operator = uuid4().hex[:6].upper(), PRIMARY.operator_id
    depot, ward, other = uuid4(), uuid4(), uuid4()

    def binding(person: UUID, role: str, entity: UUID) -> Binding:
        scope = Scope(operator, person, SITE, entity, uuid4())
        return Binding(subject=str(person), role=role, scope=scope)

    keeper = binding(PRIMARY.principal_id, "warehouse", depot)
    nurse = binding(PRIMARY.principal_id, "capture", depot)
    boss = binding(PRIMARY.principal_id, "manager", ward)
    clerk = binding(PRIMARY.principal_id, "billing", other)
    approver = binding(uuid4(), "approver", other)
    held = (keeper, nurse, boss, clerk, approver)
    with admin.begin() as conn:
        sql = conn.exec_driver_sql
        sql(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (operator, approver.scope.principal_id, approver.subject),
        )
        for entity in (depot, ward, other):
            sql(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (operator, entity, f"{run}-{entity.hex[:6]}"),
            )
            sql("INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity))
        for one in held:
            sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (
                    operator, one.scope.assignment_id, one.scope.principal_id, SITE,
                    one.scope.entity_id, one.role,
                ),
            )  # fmt: skip
    keys = PatientKeys(synthetic=True)
    access = Access(runtime, "demo", held, FixedRoles(), patients=keys)
    who = (access, keeper.subject, keeper)

    # A unit that was sent away gets no second label here, and is not discarded here.
    label, stays = f"{run}-1", f"{run}-2"
    item = add_item(
        *who, uuid4(), AddItemRequest(added_at=now(), code=run, base_unit="each")
    ).result.id  # fmt: skip
    (unit,) = (u for i in read_items(*who).items if i.item_id == item for u in i.units)
    line = ReceivedLine(
        item_id=item, conversion_id=unit.conversion_id, quantity="2", lot_code=run,
        expiry=date(2099, 1, 1), serials=(label, stays),
    )  # fmt: skip
    receive_goods(
        *who, uuid4(),
        ReceiveGoodsRequest(
            received_at=now(), source="Maker", external_ref=run, lines=(line,)
        ),
    )  # fmt: skip
    (stock,) = (i for i in read_availability(*who, None).items if i.item_id == item)
    send(
        *who, uuid4(),
        ShipmentRequest(
            sent_at=now(), lot_id=stock.lots[0].lot_id, to_site_id=SITE,
            to_entity_id=ward, serials=(label,),
        ),
    )  # fmt: skip

    def again(serial: str) -> object:
        request = ReprintRequest(printed_at=now(), reason="torn")
        return reprint(*who, uuid4(), serial, request)

    def drop(serial: str) -> object:
        request = DiscardRequest(discarded_at=now(), reason="damaged")
        return discard(access, nurse.subject, nurse, uuid4(), serial, request)

    refused("label_ended", lambda: again(label))
    again(stays)
    refused("not_found", lambda: drop(label))
    drop(stays)

    # A centre locks the faulty scanner away first. It still gets another one.
    def act(
        by: Binding, step: Step, model: Any, target: UUID | None = None, **facts: Any
    ) -> UUID:
        request = model(recorded_at=now(), **facts)
        result, _ = change(
            access, by.subject, by, uuid4(), step, request, request.recorded_at, target
        )
        return result.receipt.event_id

    broken, spare = f"SC-{run}-1", f"SC-{run}-2"
    for by, tag, state in ((boss, broken, "in_use"), (keeper, spare, "spare")):
        act(
            by, "add", hw.HardwareRequest, asset_tag=tag, kind="scanner", state=state
        )  # fmt: skip
    case = act(
        boss, "report", hw.HardwareFault, asset_tag=broken, fault_at=now(),
        diagnosis="does_not_read",
    )  # fmt: skip
    act(boss, "settle", hw.FaultySettled, case, outcome="quarantined")
    act(
        keeper, "send", hw.ReplacementSent, case, asset_tag=spare, courier="Rider 7",
        eta=now() + timedelta(hours=5),
    )  # fmt: skip
    act(boss, "close", hw.ReplacementTested, case, scanned=True)
    (done,) = board(access, boss.subject, boss).cases
    assert (done.replacement_tag, done.settled) == (spare, "quarantined")
    assert done.closed_at is not None

    # Two people confirm one photo at once. The second learns that it is decided.
    def confirm(photo: UUID) -> str:
        request = PhotoReviewRequest(
            reviewed_at=now(), decision="confirmed", fields={"serial": stays}
        )
        try:
            review_photo(access, nurse.subject, nurse, uuid4(), photo, request)
        except Refused as error:
            return error.code
        return "done"

    for _ in range(5):
        photo = read_photo(
            access, nurse.subject, nurse, StandIn(), uuid4(), now(), "label",
            hide(dot(), "label", {"serial": {"value": stays, "confidence": 0.9}}),
        ).result.photo.photo_id  # fmt: skip
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(confirm, (photo, photo))) == [
                "already_decided",
                "done",
            ]

    # A report that the project would refuse as too old must not stop the later ones.
    with admin.connect() as conn:
        sql = conn.exec_driver_sql
        sql("SELECT public.usage_choose(true, 'configuration', NULL, NULL)")
        for weeks in (14, 2):
            sql(
                """INSERT INTO usage_report (deployment_id, event, deployment_type,
                       release, week_start, scan_used)
                   SELECT deployment_id, 'week', 'self_hosted', '0.0.1',
                       date_trunc('week', now() AT TIME ZONE 'UTC')::date - %s, true
                   FROM installation""",
                (weeks * 7,),
            )
        sql("SELECT public.usage_prepare('0.0.1', 'self_hosted')")
        waiting = sql(
            """SELECT (date_trunc('week', now() AT TIME ZONE 'UTC')::date - week_start)/7
               FROM usage_report WHERE event = 'week' AND release = '0.0.1'
                 AND sent_at IS NULL AND cleared_at IS NULL"""
        )
        found: list[int] = list(waiting.scalars())
        assert 14 not in found and 2 in found, found
        conn.rollback()

    # Today is the day of the centre. One of these two zones always has another date.
    zone = "Etc/GMT+12" if now().hour < 12 else "Pacific/Kiritimati"
    with admin.begin() as conn:
        site: str = conn.exec_driver_sql(
            "SELECT timezone FROM site WHERE (operator_id, id) = (%s,%s)",
            (operator, SITE),
        ).scalar_one()
        conn.exec_driver_sql(
            "UPDATE site SET timezone = %s WHERE (operator_id, id) = (%s,%s)",
            (zone, operator, SITE),
        )
        today: date = conn.exec_driver_sql(
            "SELECT timezone(%s, clock_timestamp())::date", (zone,)
        ).scalar_one()
        assert today != conn.exec_driver_sql("SELECT current_date").scalar_one()
    try:

        def decide(target: UUID) -> str:
            with scoped_transaction(runtime, approver.scope) as conn:
                proof = issue_proof(
                    conn, approver.scope, "finance.rate.decide", f"rate/{target}",
                    Evidence("mfa", now()),
                )  # fmt: skip
            body = RateDecisionRequest(
                decided_at=now(), verdict="approve", reason="checked_contract",
                proof_id=proof.proof_id,
            )  # fmt: skip
            done = decide_rate(
                access, approver.subject, approver, uuid4(), target, body
            )
            return done.result.change.state

        def ends(on: date) -> UUID:
            body = RateEndRequest(
                requested_at=now(), source_ref="letter/9", effective_from=on
            )
            done = request_change(access, clerk.subject, clerk, uuid4(), rate, body)
            return done.result.change.change_id

        body = RateRequest.model_validate(
            dict(
                requested_at=now(), setting="centre", payer="PAYER", contract=run,
                package="HD", service="HD", disposition="FIRST", currency="INR",
                amount_minor=300_000, source_ref="contract/1",
                effective_from=today - timedelta(days=9),
            )
        )  # fmt: skip
        rate = request_rate(
            access, clerk.subject, clerk, uuid4(), body
        ).result.change.change_id
        assert decide(rate) == "approved"
        assert read_rates(access, clerk.subject, clerk).today == today
        refused("rate_already_used", lambda: ends(today - timedelta(days=1)))
        assert decide(ends(today)) == "approved"
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE site SET timezone = %s WHERE (operator_id, id) = (%s,%s)",
                (site, operator, SITE),
            )
    print("Verified a sent label, a device put away first and the day of the centre.")
