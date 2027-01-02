"""Replace a dialyzer during a session, and keep both units, uses and stock right."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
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
from app.stock.issue.contracts import ReplacementRequest, UseRequest, UseView
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import (
    read_serial,
    read_use,
    record_use,
    replace_dialyzer,
)
from tools.ci.services.identity import PRIMARY, SITE, X, denied

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2026, 9, 21)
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
    station, loop = uuid4(), uuid4()
    operator, person = PRIMARY.operator_id, PRIMARY.principal_id
    nurse, stores = (
        Binding(
            subject=str(person), role=role,
            scope=Scope(operator, person, SITE, X, uuid4()),
        )
        for role in ("capture", "warehouse")
    )  # fmt: skip
    place = (operator, SITE, X)
    with admin.begin() as conn:
        for binding in (nurse, stores):
            conn.exec_driver_sql(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (operator, binding.scope.assignment_id, person, SITE, X, binding.role),
            )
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
        runtime, "demo", (nurse,), FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    who = (access, nurse.subject, nurse)
    stock = LedgerStock()

    def now() -> datetime:
        return datetime.now(UTC)

    catalogue = Catalogue(runtime)
    item, tubing, recipe = uuid4(), uuid4(), uuid4()
    lots, receipts = {item: uuid4(), tubing: uuid4()}, {}
    for n, made in enumerate(lots):
        unit, receipt, line, receipts[made] = uuid4(), uuid4(), uuid4(), uuid4()
        catalogue.add_item(PRIMARY, made, f"SWAP-{run}-{n}", "each")
        catalogue.add_conversion(PRIMARY, unit, made, 1, "each", "1")
        catalogue.receive(
            PRIMARY, receipt, "supplier", f"SWAP-{run}-{n}", line, made, unit, "20",
            lots[made], f"SWAP-{run}-{n}", FAR, receipts[made],
        )  # fmt: skip
    catalogue.add_recipe(PRIMARY, recipe, f"SWAP-{run}", 1, [(uuid4(), tubing, "1")])

    def label(name: str) -> str:
        serial = f"{run}-{name}"
        catalogue.issue_label(
            stores.scope, uuid4(), serial, "OPERATOR", 1, "WAREHOUSE", lots[item],
            receipts[item],
        )  # fmt: skip
        return serial

    names = [f"{run}-S{n}" for n in range(4)]
    content = (
        HEADER + "".join(f"{name},{SITE},{DAY},AM,P-{run},HD,PAYER\n" for name in names)
    ).encode()
    commit_roster(*who, uuid4(), content, sha256(content).hexdigest(), DAY, now())
    booked = {s.source_booking_id: s for s in read_roster(*who, DAY).sessions}

    def begin(name: str) -> SessionView:
        return start_session(
            *who, uuid4(), booked[name].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=station, loop_id=loop, loop_version=1,
                patient_confirmed=True,
            ),
        ).result.session  # fmt: skip

    def scan(serial: str, kit: bool = True, **more: Any) -> dict[str, Any]:
        opened = [dict(line_id=uuid4(), lot_id=lots[tubing], quantity="1")]
        return {
            "occurred_at": now(),
            "serial": serial,
            "serial_version": read_serial(*who, serial).version,
            "capture": "barcode",
            "kit": {"recipe_id": recipe, "components": opened} if kit else None,
            **more,
        }

    def use(session: SessionView, serial: str) -> UseView:
        request = UseRequest.model_validate(scan(serial))
        return record_use(
            *who, uuid4(), session.session_id, session.version, request
        ).result.use

    def swap(
        session: SessionView, serial: str, key: UUID | None = None, **more: Any
    ) -> UseView:
        request = ReplacementRequest.model_validate(
            scan(serial, **{"kit": False, "reason": "clotted", **more})
        )
        return replace_dialyzer(
            *who, key or uuid4(), session.session_id, session.version, request
        ).result.use

    def on_hand() -> dict[UUID, str | None]:
        found = read_availability(*who, None).items
        return {i.item_id: i.lots[0].on_hand for i in found if i.item_id in lots}

    first, second, third, spare = (label(n) for n in ("ONE", "TWO", "THREE", "FOUR"))
    session = begin(names[0])
    refused("use_not_recorded", lambda: swap(session, second))
    use(session, first)
    early = now() - timedelta(hours=1)
    refused("reversed_times", lambda: swap(session, second, occurred_at=early))
    refused("same_dialyzer", lambda: swap(session, first))
    seen = swap(session, second)
    # The session still shows its first dialyzer, and then the one that followed.
    assert (seen.serial, [r.serial for r in seen.replacements]) == (first, [second])
    assert seen.replacements[0].reason == "clotted"
    assert on_hand() == {item: "18", tubing: "19"}
    refused("use_already_recorded", lambda: use(session, third))
    # Nor does an earlier one of this session come back.
    refused("same_dialyzer", lambda: swap(session, first))
    # It was meant for the first one, and another one is on record by now.
    refused("dialyzer_changed", lambda: swap(session, third, replaces=first))

    # Two people replace it at once. Both units count only if both were really used,
    # and each replaces the one before it.
    def attempt(serial: str) -> str:
        try:
            swap(session, serial, kit=True, reason="leaked")
        except Refused as error:
            return error.code
        return "done"

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(attempt, (third, spare))) == ["done", "done"]
    assert on_hand() == {item: "16", tubing: "17"}
    with admin.connect() as conn:
        chain = conn.exec_driver_sql(
            """SELECT count(*), count(replaces), count(DISTINCT replaces)
               FROM serial_use WHERE session_id = %s""",
            (session.session_id,),
        ).one()
    assert tuple(chain) == (4, 3, 3)

    done = finish_session(
        *who, uuid4(), session.session_id, session.version,
        FinishRequest(occurred_at=now(), outcome="shortened", reason="clotting"), stock,
    ).result.session  # fmt: skip
    assert done.disposition is not None and done.disposition.ownership == "FIRST"
    # Every unit is used up, also the one that ran for a minute only.
    assert {read_serial(*who, s).state for s in (first, second, third, spare)} == {
        "EXHAUSTED"
    }

    # A replacement can be recorded late, once, and a repeat gives the first answer.
    late, later = label("LATE"), label("LATER")
    other = begin(names[1])
    use(other, late)
    key, at = uuid4(), now()
    ended = finish_session(
        *who, uuid4(), other.session_id, other.version,
        FinishRequest(occurred_at=now(), outcome="completed"), stock,
    ).result.session  # fmt: skip
    request = ReplacementRequest.model_validate(
        scan(later, kit=False, reason="leaked", occurred_at=at, replaces=late)
    )
    for created in (True, False):
        saved = replace_dialyzer(*who, key, other.session_id, ended.version, request)
        assert saved.created is created and len(saved.result.use.replacements) == 1
    refused("uses_exhausted", lambda: swap(ended, first, occurred_at=at))

    # The tables hold the rule as well: one first dialyzer, and no replacement of another
    # session's dialyzer.
    third_session = begin(names[2])
    use(third_session, label("ALONE"))
    with admin.connect() as conn:
        foreign = conn.exec_driver_sql(
            "SELECT id FROM serial_use WHERE session_id = %s", (session.session_id,)
        ).scalars().first()  # fmt: skip
    fresh = label("FRESH")
    for replaces, code in ((None, "23505"), (foreign, "23514")):
        with denied(code), admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO serial_use (operator_id, site_id, entity_id, session_id,
                    serial_id, use_no, patient_ref, capture, verification_kind,
                    verified_by, event_id, actor_id, replaces, replaced_reason)
                   SELECT s.operator_id, s.site_id, s.entity_id, c.id, s.id, 1,
                       c.patient_ref, 'barcode', 'operator_lot', s.actor_id, o.event_id,
                       s.actor_id, %s, %s
                   FROM serial_unit s, care_session c, observation o
                   WHERE s.serial = %s AND c.id = %s
                     AND (o.operator_id, o.site_id, o.entity_id)
                         = (s.operator_id, s.site_id, s.entity_id)
                     AND NOT EXISTS (SELECT FROM serial_use u WHERE u.event_id = o.event_id)
                   ORDER BY o.occurred_at DESC LIMIT 1""",
                (
                    replaces, "x" if replaces else None, fresh,
                    third_session.session_id,
                ),
            )  # fmt: skip
    assert read_use(*who, third_session.session_id).replacements == ()
    print("Verified replaced dialyzers, their order, their stock and late entries.")
