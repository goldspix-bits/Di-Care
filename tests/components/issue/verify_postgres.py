"""Exercise accepted uses and the stock ledger under real grants and locks.

Runs after the session proof on the same disposable database.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from hashlib import sha256
from time import monotonic, sleep
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, event, text
from sqlalchemy.exc import IntegrityError

from app.centre.guard.service import stations
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.patients.keys import PatientKeys
from app.sessions.contracts import (
    FinishRequest,
    OpenedSupply,
    SessionView,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import (
    commit_roster,
    finish_session,
    read_roster,
    read_session,
    record_undelivered,
    start_session,
)
from app.stock.catalogue.service import Catalogue
from app.stock.issue.contracts import UseRequest
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import (
    Recorded,
    find_lots,
    read_kits,
    read_serial,
    read_use,
    record_use,
)
from tools.ci.services.identity import (
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    X,
    denied,
)

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2026, 3, 2)
STATION, LOOP = UUID(int=901), UUID(int=902)
DIALYZER, TUBING, SALINE, SPARE = (UUID(int=i) for i in range(30_001, 30_005))
RECIPE = UUID(int=30_010)
# One lot each: usable dialyzers, expired dialyzers, and three component lots.
LOTS = {name: UUID(int=30_100 + i) for i, name in enumerate(("dz", "old", "tb", "sl"))}
LOTS["sp"], LOTS["tb_old"] = UUID(int=30_110), UUID(int=30_111)
TABLES = (
    "serial_use",
    "actual_component",
    "stock_movement",
    "service_disposition",
    "observation",
    "command_receipt",
    "event_outbox",
)
BOOKINGS = {
    "A1": "PA", "A2": "PA", "A3": "PA", "A4": "PA", "B1": "PB", "B2": "PB",
    "C1": "PC", "C2": "PC", "D1": "PD", "E1": "PE", "F1": "PF", "F2": "PF",
    "G1": "PG", "G2": "PG", "H1": "PH", "I1": "PI", "J1": "PJ", "K1": "PK",
    "L1": "PL", "M1": "PM", "M2": "PN",
    "N1": "PO", "N2": "PO", "N3": "PO", "N4": "PO", "N5": "PO",
}  # fmt: skip


def refused(code: str, call: Callable[[], object]) -> Refused:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return error
    raise AssertionError(f"Expected {code}")


def site_day(admin: Engine) -> date:
    """Today at the site. The UTC date is behind it for part of every day."""
    with admin.connect() as conn:
        day: date = conn.execute(
            text(
                "SELECT timezone(timezone, now())::date FROM site"
                " WHERE operator_id=:o AND id=:s"
            ),
            {"o": PRIMARY.operator_id, "s": SITE},
        ).scalar_one()
    return day


def seed(admin: Engine, runtime: Engine) -> None:
    today = site_day(admin)
    with admin.begin() as conn:
        conn.exec_driver_sql("""
            GRANT SELECT, INSERT ON public.serial_use, public.actual_component,
                public.stock_movement TO scope_reader;
            GRANT UPDATE (state, version) ON public.serial_unit TO scope_reader;
        """)
        # The migration already posted every earlier receipt and opened supply.
        assert conn.exec_driver_sql("""
            SELECT (SELECT count(*) FROM lot_receipt),
                   (SELECT count(*) FROM stock_movement WHERE kind='receipt'),
                   (SELECT sum(qty) FROM lot_receipt)
                     = (SELECT sum(qty_signed) FROM stock_movement WHERE kind='receipt')
        """).one() == (3, 3, True)
        assert conn.exec_driver_sql(
            "SELECT lot_id, qty_signed FROM stock_movement WHERE kind='waste'"
        ).all() == [(UUID(int=905), Decimal("-0.5"))]
        conn.exec_driver_sql(
            """UPDATE centre_loop SET version=version+1, status='released',
                confirmed_version=version+1, confirmed_at=now(),
                confirmed_until=now()+interval '1 hour'
                WHERE operator_id=%s AND entity_id=%s AND loop_id=%s""",
            (PRIMARY.operator_id, X, LOOP),
        )
    catalogue = Catalogue(runtime)
    names = {DIALYZER: "DZ", TUBING: "TUBING", SALINE: "SALINE", SPARE: "SPARE"}
    for item, code in names.items():
        catalogue.add_item(PRIMARY, item, code, "each")
        catalogue.add_conversion(
            PRIMARY, UUID(int=item.int + 1000), item, 1, "each", "1"
        )
    received = {
        "dz": (DIALYZER, "20", today),
        "old": (DIALYZER, "2", today - timedelta(days=1)),
        "tb": (TUBING, "50", today + timedelta(days=90)),
        "sl": (SALINE, "50", None),
        "sp": (SPARE, "50", today),
        "tb_old": (TUBING, "5", today - timedelta(days=1)),
    }
    for n, (name, (item, quantity, expiry)) in enumerate(received.items()):
        base = 32_000 + n * 10
        catalogue.receive(
            PRIMARY, UUID(int=base), "supplier", f"USE-GRN-{n}", UUID(int=base + 1),
            item, UUID(int=item.int + 1000), quantity, LOTS[name], f"USE-{name}",
            expiry, UUID(int=base + 2),
        )  # fmt: skip
    catalogue.add_recipe(
        PRIMARY, RECIPE, "HD-KIT", 1,
        [(UUID(int=33_001), TUBING, "1"), (UUID(int=33_002), SALINE, "0.5")],
    )  # fmt: skip
    for n in range(1, 12):
        catalogue.issue_label(
            PRIMARY, UUID(int=34_000 + n), f"use-{n}", "OPERATOR", 2, "WAREHOUSE",
            LOTS["dz"], UUID(int=32_002),
        )  # fmt: skip
    catalogue.issue_label(
        PRIMARY, UUID(int=34_050), "use-old", "OPERATOR", 2, "WAREHOUSE",
        LOTS["old"], UUID(int=32_012),
    )  # fmt: skip


def verify(admin: Engine, runtime: Engine) -> None:
    seed(admin, runtime)
    bindings = tuple(
        Binding(subject=str(scope.principal_id), role="capture", scope=scope)
        for scope in (PRIMARY, COVER, SECOND, SITE_ONLY)
    )
    primary, cover, other_operator, site_only = bindings
    access = Access(
        runtime, "demo", bindings, FixedRoles(), patients=PatientKeys(synthetic=True)
    )
    who = (access, primary.subject, primary)
    stock = LedgerStock()
    counter = iter(range(40_000, 50_000))

    def key() -> UUID:
        return UUID(int=next(counter))

    def now() -> datetime:
        return datetime.now(UTC)

    def counts() -> dict[str, int]:
        with admin.connect() as conn:
            return {
                table: conn.scalar(text(f"SELECT count(*) FROM {table}"))
                for table in TABLES
            }

    def grew(before: dict[str, int], **expected: int) -> None:
        after = counts()
        actual = {t: after[t] - before[t] for t in TABLES if after[t] != before[t]}
        assert actual == expected, actual

    accepted = dict(observation=1, command_receipt=1, event_outbox=1)
    content = (
        HEADER
        + "".join(
            f"{name},{SITE},{DAY},AM,{patient},HD,PAYER\n"
            for name, patient in BOOKINGS.items()
        )
    ).encode()
    commit_roster(*who, key(), content, sha256(content).hexdigest(), DAY, now())
    drafts = {view.source_booking_id: view for view in read_roster(*who, DAY).sessions}
    assert len(drafts) == len(BOOKINGS)
    patient = {name: view.patient_id for name, view in drafts.items()}
    (station,) = [s for s in stations(*who) if s.station_id == STATION]

    def start(name: str) -> SessionView:
        return start_session(
            *who, key(), drafts[name].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=STATION, loop_id=LOOP,
                loop_version=station.loop_version, patient_confirmed=True,
            ),
        ).result.session  # fmt: skip

    def finish(session: SessionView, at: datetime | None = None) -> SessionView:
        return finish_session(
            *who, key(), session.session_id, session.version,
            FinishRequest(occurred_at=at or now(), outcome="completed"), stock,
        ).result.session  # fmt: skip

    def undelivered(name: str, *opened: OpenedSupply) -> SessionView:
        return record_undelivered(
            *who, key(), drafts[name].booking_id, 1,
            UndeliveredRequest(
                occurred_at=now(), outcome="cancelled", reason="patient_unwell",
                opened=opened,
            ), stock,
        ).result.session  # fmt: skip

    def request(serial: str, version: int = 0, **changes: Any) -> UseRequest:
        components = changes.pop("components", None) or [
            dict(line_id=key(), lot_id=LOTS["tb"], quantity="1"),
            dict(line_id=key(), lot_id=LOTS["sl"], quantity="0.5"),
        ]
        return UseRequest.model_validate(
            {
                "occurred_at": now(),
                "serial": serial,
                "serial_version": version,
                "capture": "barcode",
                "kit": {"recipe_id": RECIPE, "components": components},
                **changes,
            }
        )

    def use(
        session: SessionView,
        body: UseRequest,
        command: UUID | None = None,
        binding: Binding = primary,
        version: int | None = None,
    ) -> Recorded:
        return record_use(
            access, binding.subject, binding, command or key(), session.session_id,
            version or session.version, body,
        )  # fmt: skip

    # A first use takes one dialyzer and the kit that was actually opened.
    a1, a2, b1 = start("A1"), start("A2"), start("B1")
    for table, marker in (
        ("serial_use", None),
        ("serial_unit", "UPDATE public.serial_unit"),
        ("actual_component", None),
        ("stock_movement", None),
        ("event_outbox", None),
    ):
        rolled_back(runtime, table, lambda: use(a1, request("USE-1")), counts, marker)
    assert read_serial(*who, "USE-1").version == 0
    refused("use_not_recorded", lambda: read_use(*who, a1.session_id))
    before, command, body = counts(), key(), request("use-1")
    first = use(a1, body, command)
    assert first.created and first.result.use.ownership.value == "FIRST"
    assert [(m.kind, m.lot_id, m.quantity) for m in first.result.use.movements] == [
        ("issue", LOTS["dz"], "-1"),
        ("use", LOTS["tb"], "-1"),
        ("use", LOTS["sl"], "-0.5"),
    ]
    grew(before, serial_use=1, actual_component=2, stock_movement=3, **accepted)
    before = counts()
    again = use(a1, body, command)
    assert not again.created and again.result == first.result
    refused("command_conflict", lambda: use(a1, request("use-1"), command))
    refused("use_already_recorded", lambda: use(a1, request("use-2")))
    refused("serial_in_use", lambda: use(a2, request("use-1", 1)))
    assert refused("wrong_patient", lambda: use(b1, request("use-1", 1))).fields == (
        "serial",
    )
    grew(before)
    ended = finish(a1)
    assert ended.disposition is not None
    assert ended.disposition.revision == 1
    assert ended.disposition.ownership and ended.disposition.ownership.value == "FIRST"
    assert ended.disposition.review_reasons == ("missing_rate",)

    # A permitted repeat for the same patient takes no second dialyzer.
    refused("serial_changed", lambda: use(a2, request("use-1", 0)))
    before = counts()
    repeat = use(a2, request("use-1", 1), binding=cover).result.use
    assert (repeat.ownership.value, repeat.use_no) == ("REPEAT", 2)
    assert [m.kind for m in repeat.movements] == ["use", "use"]
    grew(before, serial_use=1, actual_component=2, stock_movement=2, **accepted)
    spent = read_serial(*who, "USE-1")
    assert (spent.state, spent.uses, spent.version) == ("EXHAUSTED", 2, 2)
    assert spent.patient_id == patient["A1"] and spent.in_use
    finish(a2)
    a3 = start("A3")
    refused("uses_exhausted", lambda: use(a3, request("use-1", 2)))

    # Patient-owned dialyzers need the explicit check and never leave our stock.
    Catalogue(runtime).issue_label(
        PRIMARY, UUID(int=34_060), "own-b", "BYO", 5, "CHAIRSIDE",
        patient_ref=patient["B1"], provenance_ref="synthetic:own-b",
    )  # fmt: skip
    seen = dict(serial_matches=True, model_matches=True, not_expired=True)
    refused("byo_check_required", lambda: use(b1, request("own-b")))
    refused(
        "byo_check_not_applicable", lambda: use(b1, request("use-3", byo_check=seen))
    )
    refused("wrong_patient", lambda: use(a3, request("own-b", byo_check=seen)))
    before = counts()
    own = use(b1, request("own-b", byo_check=seen)).result.use
    assert (own.ownership.value, own.verification) == ("BYO", "byo_visual")
    assert [m.kind for m in own.movements] == ["use", "use"]
    grew(before, serial_use=1, actual_component=2, stock_movement=2, **accepted)

    # Blocked stock writes nothing.
    before = counts()
    refused("unknown_serial", lambda: use(a3, request("absent")))
    refused("lot_expired", lambda: use(a3, request("use-old")))
    refused("lot_expiry_unknown", lambda: use(a3, request("ab-1")))

    def component(lot: UUID, **extra: Any) -> list[dict[str, Any]]:
        return [dict(line_id=key(), lot_id=lot, quantity="2", **extra)]

    replaced = dict(substituted_for=TUBING, substitution_reason="out_of_stock")
    for code, components in (
        ("unknown_lot", component(UUID(int=1))),
        ("lot_expired", component(LOTS["tb_old"])),
        ("substitution_required", component(LOTS["sp"])),
        ("serial_required", component(LOTS["dz"], **replaced)),
    ):
        refused(code, partial(use, a3, request("use-2", components=components)))
    unplanned = request("use-2")
    unplanned = unplanned.model_copy(
        update={"kit": unplanned.kit.model_copy(update={"recipe_id": UUID(int=1)})}
    )
    refused("unknown_recipe", lambda: use(a3, unplanned))
    refused("stale_version", lambda: use(a3, request("use-2"), version=1))
    c1 = drafts["C1"]
    refused("session_not_started", lambda: use(c1, request("use-2")))
    early = request("use-2", occurred_at=now() - timedelta(hours=1))
    refused("reversed_times", lambda: use(a3, early))
    late = request("use-2", occurred_at=now() + timedelta(hours=1))
    refused("time_in_future", lambda: use(a3, late))
    grew(before)
    manual = request(
        "use-2", capture="manual", capture_reason="damaged_label",
        components=component(LOTS["sp"], **replaced),
    )  # fmt: skip
    swapped = use(a3, manual).result.use
    assert swapped.capture == "manual"
    assert swapped.components[0].substituted_for == TUBING
    assert swapped.components[0].item_code == "SPARE"
    finish(a3)

    # A scan that arrives after the end corrects the disposition by revision.
    c1 = start("C1")
    during = now()
    c1 = finish(c1)
    assert c1.disposition and c1.disposition.review_reasons[0] == "missing_scan"
    refused("after_session_end", lambda: use(c1, request("use-4")))
    before = counts()
    delayed = use(c1, request("use-4", occurred_at=during)).result.session
    assert delayed.disposition and delayed.disposition.revision == 2
    assert delayed.disposition.review_reasons == ("missing_rate",)
    grew(
        before, serial_use=1, actual_component=2, stock_movement=3,
        service_disposition=1, **accepted,
    )  # fmt: skip

    # The same times give the same answer, whichever request arrives first.
    def in_order(name: str, serial: str, scan_first: bool) -> SessionView:
        running, ended = start(name), now() + timedelta(seconds=1)
        scanned = ended + timedelta(seconds=1)
        steps: list[Callable[[], object]] = [
            # Read the session again, as a client does after any change.
            lambda: use(
                read_session(*who, drafts[name].session_id),
                request(serial, occurred_at=scanned),
            ),
            partial(finish, running, ended),
        ]
        if not scan_first:
            steps.reverse()
        steps[0]()
        code = "before_recorded_use" if scan_first else "after_session_end"
        assert refused(code, steps[1]).fields == ("occurred_at",)
        if scan_first:
            # Ending stays possible. The scan's own time is accepted.
            assert read_session(*who, running.session_id).state == "started"
            running = finish(running, scanned)
        return read_session(*who, running.session_id)

    m1 = in_order("M1", "use-10", scan_first=True)
    assert m1.state == "completed" and m1.disposition
    assert m1.disposition.ownership == "FIRST"
    m2 = in_order("M2", "use-11", scan_first=False)
    assert m2.state == "completed" and m2.disposition
    assert m2.disposition.ownership is None

    # Opened supplies leave stock once, under the outcome that wasted them.
    def opened(lot: UUID, item: UUID, serial: str | None = None) -> OpenedSupply:
        return OpenedSupply(
            line_id=key(), item_id=item, lot_id=lot, quantity="1", serial=serial
        )

    before = counts()
    dz = partial(opened, LOTS["dz"], DIALYZER)
    refused("serial_required", lambda: undelivered("D1", dz()))
    refused("unknown_serial", lambda: undelivered("D1", dz("absent")))
    refused("unknown_serial", lambda: undelivered("D1", dz("use-old")))
    refused("serial_unavailable", lambda: undelivered("D1", dz("use-5"), dz("use-5")))
    grew(before)
    assert read_serial(*who, "USE-5").state == "AVAILABLE"
    wasted = undelivered("D1", dz("use-5"), opened(LOTS["tb"], TUBING))
    assert wasted.opened[0].serial == "USE-5" and wasted.disposition is None
    grew(before, stock_movement=2, **accepted)
    assert read_serial(*who, "USE-5").state == "DISCARDED"
    d1 = read_session(*who, drafts["D1"].session_id)
    refused("session_not_delivered", lambda: use(d1, request("use-6")))
    e1 = start("E1")
    refused("serial_unavailable", lambda: use(e1, request("use-5", 1)))
    # A cancellation cannot discard a unit that belongs to someone else, whether
    # the association comes from the label or from an earlier use.
    before = counts()
    Catalogue(runtime).issue_label(
        PRIMARY, UUID(int=34_090), "use-named", "OPERATOR", 2, "WAREHOUSE",
        LOTS["dz"], UUID(int=32_002), patient_ref=patient["A1"],
    )  # fmt: skip
    assert patient["A1"] != patient["C2"]
    for serial in ("USE-2", "USE-NAMED", "USE-1"):
        held = read_serial(*who, serial)
        refused("wrong_patient", partial(undelivered, "C2", dz(serial)))
        assert read_serial(*who, serial) == held
    grew(before)
    # USE-4 left stock at its first use, so discarding it moves nothing.
    before = counts()
    undelivered("C2", dz("use-4"))
    grew(before, **accepted)

    # Scopes stay separate, including for identifiers known elsewhere.
    for binding in (other_operator, site_only):
        ask = (access, binding.subject, binding)
        refused("not_found", partial(read_serial, *ask, "USE-1"))
        refused("not_found", partial(read_use, *ask, a1.session_id))
        refused("not_found", partial(use, e1, request("use-6"), binding=binding))
        assert find_lots(*ask, "USE-tb").lots == () and read_kits(*ask).kits == ()
    (lot,) = find_lots(*who, " USE-dz ").lots
    assert (lot.lot_id, lot.item_code, lot.labelled) == (LOTS["dz"], "DZ", True)
    (kit,) = [k for k in read_kits(*who).kits if k.code == "HD-KIT"]
    assert [(c.item_code, c.quantity) for c in kit.components] == [
        ("TUBING", "1"),
        ("SALINE", "0.5"),
    ]

    # Compete for one serial: same patient, two patients, and one command twice.
    def race(serial: str, *calls: Callable[[], object]) -> list[object]:
        return contend(admin, serial_lock(serial), list(calls))

    f1, f2 = start("F1"), start("F2")
    results = race(
        "USE-6",
        lambda: use(f1, request("use-6")),
        lambda: use(f2, request("use-6")),
    )
    assert [r for r in results if not isinstance(r, Recorded)] == ["serial_in_use"]
    g1, h1 = start("G1"), start("H1")
    results = race(
        "USE-7",
        lambda: use(g1, request("use-7")),
        lambda: use(h1, request("use-7")),
    )
    assert [r for r in results if not isinstance(r, Recorded)] == ["wrong_patient"]
    i1, same, body = start("I1"), key(), request("use-8")
    results = race("USE-8", lambda: use(i1, body, same), lambda: use(i1, body, same))
    assert sorted(r.created for r in results if isinstance(r, Recorded)) == [
        False,
        True,
    ]
    # Discarding and using the same unit cannot both succeed.
    j1 = start("J1")
    results = race(
        "USE-9",
        lambda: use(j1, request("use-9")),
        lambda: undelivered("K1", dz("use-9")),
    )
    assert sum(isinstance(r, str) for r in results) == 1, results
    used_nine = isinstance(results[0], Recorded)

    # A unit wasted before it had a label can never be labelled and issued. Each
    # lot below received exactly one dialyzer.
    def single(n: int) -> tuple[UUID, Callable[[], object], Callable[[], object]]:
        base, lot = 35_000 + n * 10, UUID(int=35_005 + n * 10)
        Catalogue(runtime).receive(
            PRIMARY, UUID(int=base), "supplier", f"ONE-{n}", UUID(int=base + 1), DIALYZER,
            UUID(int=DIALYZER.int + 1000), "1", lot, f"ONE-{n}", today, UUID(int=base + 2),
        )  # fmt: skip

        def label() -> object:
            try:
                Catalogue(runtime).issue_label(
                    PRIMARY, UUID(int=base + 3), f"ONE-{n}", "OPERATOR", 2, "WAREHOUSE",
                    lot, UUID(int=base + 2),
                )  # fmt: skip
            except IntegrityError as error:
                assert "stock on hand" in str(error.orig), error
                return "not_on_hand"
            return "labelled"

        return lot, label, lambda: undelivered(f"N{n}", opened(lot, DIALYZER))

    today = site_day(admin)
    one, label, waste = single(1)
    waste()
    assert label() == "not_on_hand"
    refused("unknown_serial", lambda: use(e1, request("one-1")))
    # Whichever command takes the lot first wins, and the other is refused.
    for n, waste_first in ((2, True), (3, False)):
        one, label, waste = single(n)
        calls = [waste, label] if waste_first else [label, waste]
        results = contend(admin, lot_lock(one), calls)
        if not waste_first:
            results.reverse()
        wasted_one, labelled = results
        if waste_first:
            assert labelled == "not_on_hand" and isinstance(wasted_one, SessionView)
        else:
            assert (labelled, wasted_one) == ("labelled", "serial_required")
        with admin.connect() as conn:
            assert conn.exec_driver_sql(
                """SELECT (SELECT count(*) FROM serial_unit WHERE lot_id=%s)
                        - (SELECT sum(qty_signed) FROM stock_movement
                           WHERE lot_id=%s AND kind='waste')""",
                (one, one),
            ).scalar_one() in (None, 1)

    # Identifiers come from the caller, so a serial can reuse the one of a waste line.
    # That must not hide the waste. One of two units is left, so one label is left.
    pair, line_id = UUID(int=35_105), key()
    Catalogue(runtime).receive(
        PRIMARY, UUID(int=35_100), "supplier", "PAIR", UUID(int=35_101), DIALYZER,
        UUID(int=DIALYZER.int + 1000), "2", pair, "PAIR", today, UUID(int=35_102),
    )  # fmt: skip
    lost = opened(pair, DIALYZER)
    undelivered("N4", lost.model_copy(update={"line_id": line_id}))
    Catalogue(runtime).issue_label(
        PRIMARY, line_id, "PAIR-1", "OPERATOR", 2, "WAREHOUSE", pair, UUID(int=35_102)
    )
    try:
        Catalogue(runtime).issue_label(
            PRIMARY, key(), "PAIR-2", "OPERATOR", 2, "WAREHOUSE", pair, UUID(int=35_102)
        )
    except IntegrityError as error:
        assert "stock on hand" in str(error.orig), error
    else:
        raise AssertionError("Two labels for the one unit that is left")
    # The labelled unit can still be discarded, once, although the identifiers match.
    undelivered("N5", opened(pair, DIALYZER, serial="PAIR-1"))
    with admin.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT sum(qty_signed) FROM stock_movement WHERE lot_id=%s", (pair,)
            ).scalar_one()
            == 0
        )

    database_rules(runtime, start("L1"), first.result.use.use_id)
    labelled_waste_rules(runtime, wasted.session_id)

    # Totals worked out by hand from the story above, not from the service.
    # Dialyzers: 1, 2, 4, 5 (waste), 6, 7, 8, 9, 10. Kits: every use except USE-2's,
    # which took two spares; one extra tubing was opened and wasted.
    kits = 9 if used_nine else 8
    with admin.connect() as conn:
        balances: dict[UUID, Decimal] = dict(
            conn.exec_driver_sql(
                """SELECT lot_id, sum(qty_signed) FROM stock_movement
                   WHERE lot_id = ANY(%s) GROUP BY 1""",
                ([*LOTS.values()],),
            )
            .tuples()
            .all()
        )
        assert balances == {
            LOTS["dz"]: 20 - 9,
            LOTS["old"]: 2,
            LOTS["tb"]: 50 - kits - 1,
            LOTS["sl"]: 50 - Decimal("0.5") * kits,
            LOTS["sp"]: 48,
            LOTS["tb_old"]: 5,
        }, balances
        assert (
            conn.exec_driver_sql("""
                SELECT count(*) FROM (SELECT serial_id FROM stock_movement
                    WHERE serial_id IS NOT NULL GROUP BY 1 HAVING count(*)>1) repeated
            """).scalar_one()
            == 0
        )
    print(
        "Verified serial uses, kit deductions, waste, replay, races, rollback and isolation."
    )


def serial_lock(serial: str) -> tuple[str, tuple[object, ...]]:
    return "SELECT 1 FROM serial_unit WHERE serial=%s FOR UPDATE", (serial,)


def lot_lock(lot: UUID) -> tuple[str, tuple[object, ...]]:
    return "SELECT public.lock_stock_lot(%s, %s, %s, %s)", (
        PRIMARY.operator_id, SITE, str(X), lot,
    )  # fmt: skip


def contend(
    admin: Engine,
    lock: tuple[str, tuple[object, ...]],
    calls: list[Callable[[], object]],
) -> list[object]:
    """Queue every call behind one lock, in order, then let them compete."""

    def settle(call: Callable[[], object]) -> object:
        try:
            return call()
        except Refused as error:
            return error.code

    with admin.connect() as holder, ThreadPoolExecutor(len(calls)) as pool:
        holder.exec_driver_sql(*lock)
        pending = []
        deadline = monotonic() + 10
        with admin.connect() as probe:
            probe.execution_options(isolation_level="AUTOCOMMIT")
            for call in calls:
                pending.append(pool.submit(settle, call))
                while (
                    probe.exec_driver_sql("""SELECT count(*) FROM pg_stat_activity
                        WHERE datname=current_database() AND usename='scope_reader'
                          AND cardinality(pg_blocking_pids(pid)) > 0""").scalar_one()
                    < len(pending)
                ):
                    assert monotonic() < deadline, "No lock wait observed"
                    sleep(0.02)
        holder.commit()
        return [future.result(timeout=10) for future in pending]


def database_rules(runtime: Engine, session: SessionView, used: UUID) -> None:
    """The database refuses what the service would never send."""
    with scoped_transaction(runtime, PRIMARY) as conn:
        # Its date is the site's, as for every command.
        started: UUID = conn.execute(
            text(
                "SELECT event_id FROM session_event"
                " WHERE session_id=:s AND kind='started'"
            ),
            {"s": session.session_id},
        ).scalar_one()
    base = dict(
        operator=PRIMARY.operator_id, site=SITE, entity=X, actor=PRIMARY.principal_id,
        session=session.session_id, event=started, used=used,
        patient=session.patient_id, stranger=UUID(int=1), dz=LOTS["dz"], tb=LOTS["tb"],
    )  # fmt: skip
    insert_use = """INSERT INTO serial_use (operator_id,site_id,entity_id,session_id,serial_id,
        use_no,patient_ref,capture,verification_kind,verified_by,event_id,actor_id)
        SELECT :operator,:site,:entity,:session,id,{use_no},{patient},'barcode','{kind}',
        :actor,:event,{actor} FROM serial_unit WHERE serial='{serial}'"""
    good = dict(
        use_no="1", patient=":patient", kind="operator_lot", actor=":actor", serial="USE-3"
    )  # fmt: skip
    insert_move = """INSERT INTO stock_movement (operator_id,site_id,entity_id,event_id,line,
        kind,lot_id,qty_signed,session_id,source_ref,actor_id)
        VALUES (:operator,:site,:entity,:event,1,'{kind}',:dz,-1,:session,:event,:actor)"""
    attempts = [
        ("23514", insert_use.format(**{**good, "use_no": "2"})),
        ("23514", insert_use.format(**{**good, "patient": ":stranger"})),
        ("23514", insert_use.format(**{**good, "kind": "byo_visual"})),
        ("23514", insert_use.format(**{**good, "serial": "USE-1", "use_no": "3"})),
        ("23514", insert_use.format(**{**good, "serial": "USE-OLD"})),
        ("42501", insert_use.format(**{**good, "actor": ":stranger"})),
        ("23514", insert_move.format(kind="issue")),
        ("23514", insert_move.format(kind="use")),
        ("23514", insert_move.format(kind="waste")),
        ("55000", "UPDATE serial_unit SET state='HELD' WHERE serial='USE-3'"),
        (
            "55000",
            "UPDATE serial_unit SET state='AVAILABLE',version=version+1 WHERE serial='USE-5'",
        ),
        (
            "23514",
            "UPDATE serial_unit SET state='LOST',version=version+1 WHERE serial='USE-3'",
        ),
        ("42501", "UPDATE serial_unit SET max_uses=9 WHERE serial='USE-3'"),
        ("42501", "DELETE FROM stock_movement"),
        ("42501", "UPDATE serial_use SET use_no=9"),
        ("42501", "UPDATE actual_component SET qty=9"),
    ]
    for code, statement in attempts:
        with denied(code), scoped_transaction(runtime, PRIMARY) as conn:
            conn.execute(text(statement), base)
    # The same statement with correct facts is accepted, so the refusals above
    # come from the changed fact.
    with scoped_transaction(runtime, PRIMARY) as conn:
        assert conn.execute(text(insert_use.format(**good)), base).rowcount == 1
        conn.rollback()


def labelled_waste_rules(runtime: Engine, session: UUID) -> None:
    """Waste from a labelled lot must name one unit that this event discarded."""
    insert = """INSERT INTO stock_movement (operator_id,site_id,entity_id,event_id,line,
        kind,lot_id,qty_signed,session_id,source_ref,serial_id,actor_id)
        SELECT :operator,:site,:entity,e.event_id,50,'waste',:lot,{quantity},:session,
               e.event_id,{source},:actor
        FROM session_event e WHERE e.session_id=:session AND e.kind='cancelled'"""
    unit = "(SELECT id FROM serial_unit WHERE serial='{}')"
    base = dict(
        operator=PRIMARY.operator_id, site=SITE, entity=X, actor=PRIMARY.principal_id,
        session=session, lot=LOTS["dz"], stranger=UUID(int=1),
    )  # fmt: skip
    for code, quantity, source in (
        ("23514", "-1", "NULL"),
        ("23514", "-1", ":stranger"),
        ("23514", "-1", unit.format("USE-3")),  # still available
        ("23514", "-2", unit.format("USE-5")),
        ("23505", "-1", unit.format("USE-5")),  # already deducted
    ):
        with denied(code), scoped_transaction(runtime, PRIMARY) as conn:
            conn.execute(text(insert.format(quantity=quantity, source=source)), base)
    # Waste from an unlabelled lot cannot claim a label from another lot.
    with denied("23514"), scoped_transaction(runtime, PRIMARY) as conn:
        conn.execute(
            text(insert.format(quantity="-1", source=unit.format("USE-3"))),
            {**base, "lot": LOTS["tb"]},
        )
    # A dialyzer with a label cannot leave as a kit component either.
    component = UUID(int=39_001)
    with scoped_transaction(runtime, PRIMARY) as conn:
        found: UUID = conn.execute(
            text("""INSERT INTO actual_component (operator_id,site_id,entity_id,id,use_id,
                    line,lot_id,qty,actor_id)
                SELECT :operator,:site,:entity,:component,u.id,49,:lot,1,:actor
                FROM serial_use u LIMIT 1 RETURNING use_id"""),
            {**base, "component": component},
        ).scalar_one()
        try:
            conn.execute(
                text("""INSERT INTO stock_movement (operator_id,site_id,entity_id,event_id,
                        line,kind,lot_id,qty_signed,session_id,source_ref,actor_id)
                    SELECT :operator,:site,:entity,u.event_id,50,'use',:lot,-1,u.session_id,
                           :component,:actor FROM serial_use u WHERE u.id = :used"""),
                {**base, "component": component, "used": found},
            )
        except IntegrityError as error:
            assert "not a kit component" in str(error.orig), error
        else:
            raise AssertionError("A labelled unit left as a kit component")
        conn.rollback()


def rolled_back(
    runtime: Engine,
    table: str,
    call: Callable[[], object],
    counts: Callable[[], dict[str, int]],
    marker: str | None = None,
) -> None:
    """Fail immediately after one write and confirm that nothing remains."""
    before, failed = counts(), False

    def inject(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        nonlocal failed
        if statement.lstrip().startswith(marker or f"INSERT INTO public.{table}"):
            failed = True
            raise RuntimeError("Injected after database write")

    event.listen(runtime, "after_cursor_execute", inject)
    try:
        call()
    except RuntimeError as error:
        assert str(error) == "Injected after database write"
    else:
        raise AssertionError(f"Expected injected failure after {table}")
    finally:
        event.remove(runtime, "after_cursor_execute", inject)
    assert failed and counts() == before, table
