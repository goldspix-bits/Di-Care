"""Compare a day with its stock, and list reservations and holds."""

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.service import commit_roster, read_roster
from app.stock.availability.contracts import (
    CancelRequest,
    LiftRequest,
    ReserveRequest,
    StockHoldRequest,
)
from app.stock.availability.service import (
    cancel_reservation,
    hold_lot,
    lift_hold,
    reserve,
)
from app.stock.catalogue.service import Catalogue
from app.stock.planning.contracts import DayPlan
from app.stock.planning.service import _expired, read_plan, read_set_aside
from tools.ci.services.identity import PRIMARY, SITE, denied

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2098, 3, 2)


def verify(admin: Engine, runtime: Engine) -> None:
    run = uuid4().hex[:6].upper()
    operator, person, entity = PRIMARY.operator_id, PRIMARY.principal_id, uuid4()
    nurse, stores = (
        Binding(
            subject=str(person), role=role,
            scope=Scope(operator, person, SITE, entity, uuid4()),
        )
        for role in ("capture", "warehouse")
    )  # fmt: skip
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO billing_entity VALUES (%s,%s,%s)",
            (operator, entity, f"plan-{run}"),
        )
        conn.exec_driver_sql(
            "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, entity)
        )
        for held in (nurse, stores):
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (operator, held.scope.assignment_id, person, SITE, entity, held.role),
            )
    access = Access(
        runtime,
        "demo",
        (nurse, stores),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    who = (access, nurse.subject, nurse)

    def now() -> datetime:
        return datetime.now(UTC)

    catalogue, scope = Catalogue(runtime), stores.scope
    dialyzer, saline, recipe = uuid4(), uuid4(), uuid4()
    lots, receipts = {}, {}
    for made, name, quantity, expiry in (
        (dialyzer, "DZ", "2", date(2099, 1, 1)),
        (saline, "SALINE", "5", date(2099, 1, 1)),
    ):
        unit, lots[made], receipts[made] = uuid4(), uuid4(), uuid4()
        code = f"{name}-{run}"
        catalogue.add_item(scope, made, code, "each")
        catalogue.add_conversion(scope, unit, made, 1, "each", "1")
        catalogue.receive(
            scope, uuid4(), "supplier", code, uuid4(), made, unit, quantity,
            lots[made], code, expiry, receipts[made],
        )  # fmt: skip
    for n in range(2):
        catalogue.issue_label(
            scope, uuid4(), f"PLAN-{run}-{n}", "OPERATOR", 1, "WAREHOUSE",
            lots[dialyzer], receipts[dialyzer],
        )  # fmt: skip
    catalogue.add_recipe(scope, recipe, f"KIT-{run}", 1, [(uuid4(), saline, "2")])
    content = (
        HEADER
        + "".join(f"{run}-{n},{SITE},{DAY},AM,P-{run}-{n},HD,PAYER\n" for n in range(3))
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now())

    def plan(day: date = DAY) -> DayPlan:
        return read_plan(*who, day)

    def saline_line(day: date = DAY) -> tuple[str, str | None, str | None]:
        ((line,),) = (kit.lines for kit in plan(day).kits)
        return line.needed, line.usable, line.short

    # Three patients need six bags and three dialyzers. There are five and two.
    assert (plan().sessions, plan().dialyzers_ready, plan().dialyzers_short) == (
        3,
        2,
        1,
    )
    assert saline_line() == ("6", "5", "1")
    assert saline_line(DAY + timedelta(days=1)) == ("0", "5", "0")
    # After its expiry, nothing of a lot can be planned.
    assert plan(date(2099, 6, 1)).dialyzers_ready == 0

    # What is set aside for a session of this day still counts for this day.
    session = read_roster(*who, DAY).sessions[0].session_id
    kept = {}
    for source in (session, uuid4()):
        kept[source] = reserve(
            *who, uuid4(),
            ReserveRequest(
                reserved_at=now(), lot_id=lots[saline], quantity="2", source_ref=source,
                expires_at=now() + timedelta(hours=1),
            ),
        ).result.id  # fmt: skip
    assert saline_line() == ("6", "3", "3")
    assert saline_line(DAY + timedelta(days=1)) == ("0", "1", "0")

    blocked = hold_lot(
        *who, uuid4(), lots[dialyzer], StockHoldRequest(held_at=now(), reason="recall")
    ).result.id
    aside = read_set_aside(*who)
    assert {r.reservation_id for r in aside.reservations} == set(kept.values())
    assert [(h.hold_id, h.reason) for h in aside.holds] == [(blocked, "recall")]
    assert plan().dialyzers_ready == 0
    lift_hold(*who, uuid4(), blocked, LiftRequest(lifted_at=now()))
    for target in kept.values():
        cancel_reservation(*who, uuid4(), target, CancelRequest(cancelled_at=now()))
    assert read_set_aside(*who).model_dump() == {"reservations": (), "holds": ()}
    assert saline_line() == ("6", "5", "1")

    # A label that belongs to a patient is no more than what its lot still has.
    with admin.connect() as conn:
        patient: UUID = conn.exec_driver_sql(
            "SELECT patient_ref FROM care_session WHERE id = %s", (session,)
        ).scalar_one()

    def more(name: str, quantity: str) -> tuple[UUID, UUID]:
        unit, lot, receipt = uuid4(), uuid4(), uuid4()
        code = f"{name}-{run}"
        catalogue.add_conversion(scope, unit, dialyzer, 1, name, "1")
        catalogue.receive(
            scope, uuid4(), "supplier", code, uuid4(), dialyzer, unit, quantity,
            lot, code, date(2099, 1, 1), receipt,
        )  # fmt: skip
        return lot, receipt

    def label(name: str, of: tuple[UUID, UUID], whose: UUID | None) -> None:
        catalogue.issue_label(
            scope, uuid4(), f"{name}-{run}", "OPERATOR", 1, "WAREHOUSE", *of, whose
        )

    def ready() -> int:
        return plan().dialyzers_ready

    def aside_for_later(lot: UUID, quantity: str, source: UUID) -> UUID:
        return reserve(
            *who, uuid4(),
            ReserveRequest(
                reserved_at=now(), lot_id=lot, quantity=quantity, source_ref=source,
                expires_at=now() + timedelta(hours=1),
            ),
        ).result.id  # fmt: skip

    shared = more("OWN", "2")
    label("OWN-1", shared, patient)
    assert ready() == 3
    # Both of its units are for another day.
    later = aside_for_later(shared[0], "2", uuid4())
    assert ready() == 2
    cancel_reservation(*who, uuid4(), later, CancelRequest(cancelled_at=now()))
    label("OWN-2", shared, None)
    assert ready() == 4
    # The lot has one unit left. It is for the patient or for anybody, not for both.
    later = aside_for_later(shared[0], "1", uuid4())
    assert ready() == 3
    # Another lot has one for the same patient, so this one is for anybody.
    label("SPARE-1", more("SPARE", "1"), patient)
    assert ready() == 4
    cancel_reservation(*who, uuid4(), later, CancelRequest(cancelled_at=now()))
    # One session needs one dialyzer, whatever number of labels its patient has.
    assert ready() == 4
    # Three patients have a label in one lot that has two units left. The first of them
    # has another one elsewhere, so nobody is short.
    with admin.connect() as conn:
        everybody: list[UUID] = list(
            conn.exec_driver_sql(
                "SELECT DISTINCT patient_ref FROM care_session WHERE id = ANY(%s)",
                ([one.session_id for one in read_roster(*who, DAY).sessions],),
            ).scalars()
        )
    assert len(everybody) == 3
    crowded = more("CROWD", "3")
    for n, one in enumerate(everybody):
        label(f"CROWD-{n}", crowded, one)
    away = [
        aside_for_later(lot, quantity, uuid4())
        for lot, quantity in ((shared[0], "2"), (crowded[0], "1"))
    ]
    assert ready() == 5
    for target in away:
        cancel_reservation(*who, uuid4(), target, CancelRequest(cancelled_at=now()))

    # A plan is read again if a day began at the centre while it was read.
    with scoped_transaction(runtime, nurse.scope) as conn:
        moment: datetime = conn.exec_driver_sql("SELECT clock_timestamp()").scalar_one()
        assert _expired(conn, moment) is False
        assert _expired(conn, moment - timedelta(days=1)) is True

    outsider = Binding(
        subject=nurse.subject, role="capture",
        scope=Scope(operator, person, SITE, entity, uuid4()),
    )  # fmt: skip
    with denied():
        read_plan(access, outsider.subject, outsider, DAY)
    print("Verified the stock that a day needs, and what is set aside.")
