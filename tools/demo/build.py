"""Make eight weeks of work at five made-up centres, and one open day.

The application's own commands do the work, so each rule holds and every record
fits the others. Each past day is made now and then moved to its date. Moving
needs the owner of an empty demonstration database, and nothing else may use it.
"""

import json
import random
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, text

from app.assist.bot.contracts import PhoneRequest
from app.assist.bot.service import enrol_phone
from app.assist.briefing.contracts import BriefingDecisionRequest, BriefingRequest
from app.assist.briefing.service import decide_briefing, draft_briefing
from app.assist.camera.policy import Camera
from app.assist.camera.service import take_image
from app.assist.gateway import StandIn, dot, hide
from app.assist.photos.service import read_photo
from app.centre.handover.contracts import CheckRequest, StaffCount, TaskRequest
from app.centre.handover.service import read_shift, record_check
from app.centre.outages.contracts import FaultRequest, ReturnRequest
from app.centre.outages.service import open_fault, return_asset
from app.centre.readings.contracts import ReadingRequest
from app.centre.readings.service import record_reading
from app.finance.comparison.contracts import (
    CompareRequest,
    InvoiceImport,
    InvoiceLine,
)
from app.finance.comparison.service import compare_day, import_invoices
from app.finance.comparison.terms import BillingTerm
from app.finance.contracts.fixture import import_fixture_rates
from app.finance.expenses.contracts import ExpenseFacts, ExpenseRequest
from app.finance.expenses.policy import ExpensePolicy
from app.finance.expenses.service import request_expense
from app.finance.rates.contracts import RatePrice
from app.finance.rates.service import read_rates, request_change
from app.finance.receipts.service import keep_file
from app.finance.scheme.policy import SchemeIntake
from app.followup.contracts import AffectedSession, IncidentRequest, ResolveRequest
from app.followup.service import open_incident, resolve_follow_up
from app.hardware.contracts import HardwareFault, HardwareRequest
from app.hardware.service import change as change_hardware
from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.monthly.contracts import MonthRequest, MonthTotals
from app.monthly.service import read_months, record_month
from app.patients.keys import PatientKeys
from app.people.contracts import AccessRequest
from app.people.service import request_access
from app.places.contracts import NewSite, PlaceRequest
from app.places.service import request_place
from app.reporting.digest.contracts import RevisionRequest
from app.reporting.digest.service import revise_digest
from app.roster.walkins.contracts import WalkInRequest
from app.roster.walkins.service import add_walk_in
from app.sessions.contracts import FinishRequest, StartRequest, UndeliveredRequest
from app.sessions.service import (
    commit_roster,
    finish_session,
    read_roster,
    record_undelivered,
    start_session,
)
from app.stock.availability.contracts import SendRequest, StockHoldRequest
from app.stock.availability.service import hold_lot, send_transfer
from app.stock.catalogue.service import Catalogue
from app.stock.counts.contracts import CountRequest
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import read_cases, record_count
from app.stock.decisions.contracts import AdjustmentRequest
from app.stock.decisions.service import request_adjustment
from app.stock.issue.contracts import Kit, KitComponent, UseRequest
from app.stock.issue.ledger import LedgerStock
from app.stock.issue.service import record_use
from app.stock.reuse.contracts import (
    ReleaseTest,
    ReuseDecision,
    ReusePolicyRequest,
)
from app.stock.reuse.service import decide_policy, record_test, request_policy
from tools.demo.people import (
    BY_LOGIN,
    CENTRES,
    ISSUER,
    PEOPLE,
    Centre,
    made,
)

OPERATOR = made("operator")
ZONE = "Asia/Kolkata"
STATIONS = 6
SHIFTS = ("AM", "PM")
MAX_USES = 4
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
PAYERS = ("SCHEME-A", "SELF")
OWNERSHIPS: tuple[Literal["FIRST", "REPEAT", "BYO"], ...] = ("FIRST", "REPEAT", "BYO")
PRICES = {"FIRST": 250_000, "REPEAT": 180_000, "BYO": 150_000}
POLICY = VariancePolicy(value_threshold_minor=100_000, currency="INR")
BILLS = ExpensePolicy(limit_minor=500_000, currency="INR")
TERMS = tuple(
    BillingTerm(
        booked_service="HD", payer=payer, ownership=ownership, setting="centre",
        contract=f"DEMO-{payer}", package="HD", service=f"HD-{ownership}",
        invoice_due_days=7,
    )
    for payer in PAYERS
    for ownership in OWNERSHIPS
)  # fmt: skip
# How often each reason is given, out of 100.
STAYED_AWAY = {
    "no_transport": 34, "unwell_at_home": 22, "did_not_come": 20, "family_event": 14,
    "in_hospital": 10,
}  # fmt: skip
ENDED_EARLY = {
    "low_blood_pressure": 40, "patient_asked": 30, "access_problem": 16,
    "machine_alarm": 14,
}  # fmt: skip
ITEMS = {"DIALYZER": 45_000, "TUBING": 18_000, "SALINE": 4_000}
# Not moved. These say how things are now, or who may work.
STILL = {
    "alembic_version", "assignment", "asset_meter", "billing_entity", "centre_loop",
    "centre_station", "job_lease", "loop_check", "loop_policy", "operator",
    "policy_binding", "principal", "region", "service_rate", "site", "site_entity",
    "step_up_proof", "writer_contact",
}  # fmt: skip


def scheme() -> SchemeIntake:
    first = CENTRES[0]
    return SchemeIntake(
        operator_id=OPERATOR, site_id=first.id, entity_id=first.entity,
        source="portal", scheme="SCHEME-A", state="KA", entity_ref="HOSP-1",
        officers=(BY_LOGIN["billing"].id,),
    )  # fmt: skip


def cameras() -> tuple[Camera, ...]:
    first = CENTRES[0]
    return (
        Camera(
            name="ro-display", operator_id=OPERATOR, site_id=first.id,
            entity_id=first.entity, meter_id=made("tds/DEMO-1"),
        ),
    )  # fmt: skip


@dataclass
class Work:
    """One centre while its story is written."""

    centre: Centre
    access: Access
    store: Catalogue
    bindings: dict[str, Binding]
    random: random.Random
    patients: tuple[str, ...]
    # The dialyzer that each patient uses now, with its version and its uses.
    using: dict[str, tuple[str, int]] = field(default_factory=dict)
    labels: int = 0
    # What is left of each delivery, by item and week.
    left: dict[tuple[str, int], int] = field(default_factory=dict)
    # The number of the open week. The past ones count from 0.
    weeks: int = 3

    def __getitem__(self, login: str) -> tuple[Access, str, Binding]:
        found = self.bindings[login]
        return self.access, found.subject, found

    def id(self, name: str) -> UUID:
        return made(f"{name}/{self.centre.code}")


def now() -> datetime:
    return datetime.now(UTC)


def chance(work: Work, percent: float) -> bool:
    return work.random.random() * 100 < percent


def _one_of(work: Work, reasons: dict[str, int]) -> str:
    return work.random.choices(list(reasons), list(reasons.values()))[0]


def _places(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        region = made("region")
        run("INSERT INTO operator VALUES (%s)", (OPERATOR,))
        run("INSERT INTO region VALUES (%s,%s,'made-up')", (OPERATOR, region))
        for person in PEOPLE:
            run(
                "INSERT INTO principal (operator_id,id,issuer,subject,display_name)"
                " VALUES (%s,%s,%s,%s,%s)",
                (OPERATOR, person.id, ISSUER, str(person.id), person.name),
            )
        for centre in CENTRES:
            code = centre.code
            place = (OPERATOR, centre.id, centre.entity)
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,%s)",
                (OPERATOR, centre.id, region, code, ZONE),
            )
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                (OPERATOR, centre.entity, f"{code}-CARE"),
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", place)
            for person in PEOPLE:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '60 days',now()+interval '365 days')""",
                    (OPERATOR, made(f"grant/{code}/{person.login}"), person.id,
                     centre.id, centre.entity, person.role),
                )  # fmt: skip
            loop, policy = made(f"loop/{code}"), made(f"policy/{code}")
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,
                       version,status,policy_id,released_at,release_until,
                       confirmed_version,confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '365 days',
                       1,now(),now()+interval '365 days')""",
                (*place, loop, policy),
            )
            for n in range(STATIONS):
                run(
                    """INSERT INTO centre_station (operator_id,site_id,entity_id,
                           station_id,loop_id) VALUES (%s,%s,%s,%s,%s)""",
                    (*place, made(f"station/{code}/{n}"), loop),
                )
            for name, unit, asset, kind, held, rising in (
                ("tds", "ppm", loop, "loop", loop, False),
                ("power", "kWh", made(f"power-meter/{code}"), "meter", None, True),
            ):
                run(
                    """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,
                           asset_id,asset_kind,loop_id,kind,unit,revision,cumulative)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s)""",
                    (*place, made(f"{name}/{code}"), asset, kind, held, name, unit,
                     rising),
                )  # fmt: skip
            run(
                "INSERT INTO loop_policy VALUES (%s,%s,%s,DEFAULT,%s,%s,1,1440)",
                (*place, policy, loop),
            )
            run(
                "INSERT INTO loop_check VALUES"
                " (%s,%s,%s,DEFAULT,%s,1,'tds','ppm',50,1440)",
                (*place, loop),
            )
            for asset, kind, name in (
                (loop, "loop", "RO-A"),
                (made(f"tds/{code}"), "meter", "Water quality, RO-A"),
                (made(f"power/{code}"), "meter", "Electricity meter"),
                (made(f"power-meter/{code}"), "machine", "Main switchboard"),
                *(
                    (made(f"station/{code}/{n}"), "station", f"Bay {n + 1}")
                    for n in range(STATIONS)
                ),
            ):
                run(
                    """INSERT INTO asset_name (operator_id,site_id,entity_id,asset_id,
                           kind,name) VALUES (%s,%s,%s,%s,%s,%s)""",
                    (*place, asset, kind, name),
                )
            looks = made(f"look/{code}")
            run(
                """INSERT INTO observation (operator_id,event_id,site_id,entity_id,actor_id,
                       event_type,schema_version,correlation_id,occurred_at,
                       business_date,site_timezone,payload)
                   VALUES (%s,%s,%s,%s,%s,'place.settings_changed',1,%s,now(),
                       timezone('Asia/Kolkata',now())::date,'Asia/Kolkata','{}')""",
                (OPERATOR, looks, centre.id, centre.entity, BY_LOGIN["admin"].id, looks),
            )  # fmt: skip
            run(
                """INSERT INTO place_setting (operator_id,site_id,entity_id,revision,
                       event_id,place_name,brand_name,colour,actor_id)
                   VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s)""",
                (*place, looks, centre.name, f"Demo {centre.name}", centre.colour,
                 BY_LOGIN["admin"].id),
            )  # fmt: skip
        rates = [
            dict(
                operator_id=str(OPERATOR), site_id=str(centre.id),
                entity_id=str(centre.entity),
                key=dict(setting="centre", payer=payer, contract=f"DEMO-{payer}",
                         package="HD", service=f"HD-{ownership}"),
                effective_from="2020-01-01", effective_until=None,
                price=dict(
                    amount_minor=amount, currency="INR", package_version=1,
                    rate_revision=str(made(f"rate/{centre.code}/{payer}/{ownership}")),
                    mapping_revision=str(made("mapping")), disposition=ownership,
                ),
            )
            for centre in CENTRES
            for payer in PAYERS
            for ownership, amount in PRICES.items()
        ]  # fmt: skip
        import_fixture_rates(conn, json.dumps(rates))


def _supplies(work: Work, week: int, day: date) -> None:
    """One delivery each week. The first one also names the items."""
    scope = work.bindings["warehouse"].scope
    for name in ITEMS:
        item, unit = work.id(f"item/{name}"), work.id(f"unit/{name}")
        if week == 0:
            work.store.add_item(scope, item, f"DEMO-{name}", "each")
            work.store.add_conversion(scope, unit, item, 1, "each", "1")
        lot = work.id(f"lot/{name}/{week}")
        quantity, shelf = 90, work.centre.saline_days if name == "SALINE" else 500
        if name == "TUBING" and work.centre.tubing_up_to is not None:
            there = sum(n for (of, _), n in work.left.items() if of == name)
            quantity = max(work.centre.tubing_up_to - there, 1)
        work.left[name, week] = quantity
        work.store.receive(
            scope, uuid4(), "Made-up supplier", f"GRN-{name}-{day:%m%d}", uuid4(),
            item, unit, str(quantity), lot, f"L{week}-{name}",
            day + timedelta(days=shelf),
            work.id(f"receipt/{name}/{week}"),
        )  # fmt: skip
    if week == 0:
        work.store.add_recipe(
            scope, work.id("kit"), "DEMO-KIT", 1,
            [(uuid4(), work.id(f"item/{name}"), "1") for name in ("TUBING", "SALINE")],
        )  # fmt: skip


def _reuse(work: Work) -> None:
    if not work.centre.reuse:
        return
    asked = request_policy(
        *work["manager"], uuid4(),
        ReusePolicyRequest(
            requested_at=now(), item_id=work.id("item/DIALYZER"), max_uses=MAX_USES,
            evidence_ref="IFU-DEMO", reason="maker_permits",
        ),
    )  # fmt: skip
    policy_id = asked[0].receipt.event_id
    access, subject, binding = work["medical"]
    with scoped_transaction(access.engine, binding.scope) as conn:
        proof = issue_proof(
            conn, binding.scope, "reuse.decide", f"reuse/{policy_id}",
            Evidence(acr="mfa", authenticated_at=now()),
        )  # fmt: skip
    decide_policy(
        access, subject, binding, uuid4(), policy_id,
        ReuseDecision(decided_at=now(), verdict="approve", reason="tests_agreed",
                      proof_id=proof.proof_id),
    )  # fmt: skip


def _lot(work: Work, week: int, name: str) -> UUID:
    return work.id(f"lot/{name}/{week}")


def _take(work: Work, week: int, name: str) -> UUID:
    """From this week's delivery. Once that is empty, from an older one."""
    if not work.left[name, week]:
        week = next(w for (of, w), n in work.left.items() if of == name and n)
    work.left[name, week] -= 1
    return _lot(work, week, name)


def _label(work: Work, week: int) -> str:
    work.labels += 1
    serial = f"SYN-{work.centre.code[-1]}-{work.labels:04d}"
    work.store.issue_label(
        work.bindings["warehouse"].scope, uuid4(), serial, "OPERATOR",
        MAX_USES if work.centre.reuse else 1, "WAREHOUSE", _lot(work, week, "DIALYZER"),
        work.id(f"receipt/DIALYZER/{week}"),
    )  # fmt: skip
    return serial


def _version(work: Work, serial: str) -> int:
    access, _, binding = work["nurse"]
    with scoped_transaction(access.engine, binding.scope) as conn:
        found: int = conn.execute(
            text("SELECT version FROM serial_unit WHERE serial = :serial"),
            {"serial": serial},
        ).scalar_one()
    return found


def _roster(work: Work, day: date) -> None:
    group = work.patients[day.weekday() % 2 :: 2]
    rows = "".join(
        f"{work.centre.code}-{day:%y%m%d}-{n:02d},{work.centre.code},{day},"
        f"{SHIFTS[n // STATIONS]},{patient},HD,{PAYERS[n % 3 == 0]}\n"
        for n, patient in enumerate(group)
    )
    content = (HEADER + rows).encode()
    commit_roster(
        *work["nurse"], uuid4(), content, sha256(content).hexdigest(), day, now()
    )


def _treat(
    work: Work, week: int, view: Any, n: int, finish: bool = True, early: int = 0
) -> None:
    """Start, scan, end and clean, as on the ward."""
    nurse = work["nurse"]
    station = made(f"station/{work.centre.code}/{n % STATIONS}")
    started = start_session(
        *nurse, uuid4(), view.session_id, 1,
        StartRequest(occurred_at=now(), station_id=station, loop_id=work.id("loop"),
                     loop_version=1, patient_confirmed=True),
    )  # fmt: skip
    version = started.result.session.version
    serial = None
    if not chance(work, work.centre.unrecorded):
        serial, used = work.using.get(view.patient_ref, ("", MAX_USES))
        if used >= (MAX_USES if work.centre.reuse else 1):
            serial, used = _label(work, week), 0
        worse = week if work.centre.declines else 1
        typed = chance(work, work.centre.typed * worse)
        done = record_use(
            *nurse, uuid4(), view.session_id, version,
            UseRequest(
                occurred_at=now(), serial=serial,
                serial_version=_version(work, serial),
                capture="manual" if typed else "barcode",
                capture_reason="label_damaged" if typed else None,
                kit=Kit(
                    recipe_id=work.id("kit"),
                    components=tuple(
                        KitComponent(line_id=uuid4(), lot_id=_take(work, week, name),
                                     quantity="1")
                        for name in ("TUBING", "SALINE")
                    ),
                ),
            ),
        )  # fmt: skip
        version = done.result.session.version
        work.using[view.patient_ref] = serial, used + 1
    if not finish:
        return
    reason = _one_of(work, ENDED_EARLY) if chance(work, early) else None
    finish_session(
        *nurse, uuid4(), view.session_id, version,
        FinishRequest(occurred_at=now(), reason=reason,
                      outcome="shortened" if reason else "completed"),
        LedgerStock(),
    )  # fmt: skip
    if reason:
        _call(work, view, True, reason)
    if serial and work.centre.reuse and work.using[view.patient_ref][1] < MAX_USES:
        record_test(
            *nurse, uuid4(), serial,
            ReleaseTest(tested_at=now(), volume_pct=work.random.randint(86, 99),
                        leak_passed=True, disinfectant_clear=True, label_readable=True,
                        evidence_ref="TEST-DEMO"),
        )  # fmt: skip


def _miss(work: Work, view: Any, reason: str = "did_not_come") -> None:
    record_undelivered(
        *work["nurse"], uuid4(), view.booking_id, 1,
        UndeliveredRequest(occurred_at=now(), outcome="missed", reason=reason),
        LedgerStock(),
    )  # fmt: skip


def _call(work: Work, view: Any, done: bool, reason: str = "did_not_come") -> None:
    nurse = work["nurse"]
    opened = open_incident(
        *nurse, uuid4(),
        IncidentRequest(
            opened_at=now(), reason=reason,
            sessions=(
                AffectedSession(
                    session_id=view.session_id, owner_id=nurse[2].scope.principal_id,
                    due_at=now() + timedelta(hours=3), action="call_the_patient",
                ),
            ),
        ),
    )  # fmt: skip
    if done:
        (waiting,) = opened.result.incident.follow_ups
        resolve_follow_up(
            *nurse, uuid4(), waiting.follow_up_id,
            ResolveRequest(resolved_at=now(), previous_revision=waiting.revision,
                           resolution="done", reason="patient_called"),
        )  # fmt: skip


def _counter(work: Work, day: date) -> int:
    """The meter in the morning. It counts on every day, also on a Sunday."""
    return (day.toordinal() - 739_000) * work.centre.power


def _read(work: Work, tds: str, power: int) -> None:
    for name, unit, value in (("tds", "ppm", tds), ("power", "kWh", str(power))):
        record_reading(
            *work["technician"], uuid4(),
            ReadingRequest(meter_id=work.id(name), value=value, unit=unit,
                           captured_at=now()),
        )  # fmt: skip


def _staff(work: Work, day: date, shift: str) -> None:
    """Who came, counted before the shift. Each gap gets an owner."""
    needed = 4
    present = needed - (
        work.random.randint(1, 2) if chance(work, work.centre.short_staffed) else 0
    )
    seen = read_shift(*work["nurse"], day, shift, work.id("kit"))
    gaps = {gap for gap in seen.gaps if not gap.startswith("staff")}
    if present < needed:
        gaps.add("staff_short")
    record_check(
        *work["nurse"], uuid4(), day, shift,
        CheckRequest(
            checked_at=now(), previous_revision=seen.revision, recipe_id=work.id("kit"),
            staff=StaffCount(present=present, needed=needed),
            tasks=tuple(
                TaskRequest(kind="gap", reason=gap,
                            owner_id=work.bindings["manager"].scope.principal_id,
                            due_at=now() + timedelta(hours=2))
                for gap in sorted(gaps)
            ),
        ),
    )  # fmt: skip


def _break(work: Work) -> None:
    """A station breaks and comes back. `_stretch` gives the repair its hours."""
    technician = work["technician"]
    station = made(f"station/{work.centre.code}/{work.random.randrange(STATIONS)}")
    opened = open_fault(
        *technician, uuid4(), station,
        FaultRequest(
            observed_at=now(), station_id=station,
            reason=work.random.choice(("blood_pump_stops", "alarm_stays_on")),
            owner_id=technician[2].scope.principal_id,
            due_at=now() + timedelta(hours=6),
        ),
    )  # fmt: skip
    return_asset(
        *technician, uuid4(), opened.result.fault_id, ReturnRequest(returned_at=now())
    )


def _count(work: Work, week: int) -> None:
    """Saturday's count. At one centre some tubing is always missing."""
    access, _, binding = work["nurse"]
    with scoped_transaction(access.engine, binding.scope) as conn:
        held = {
            row.lot_id: row.quantity
            for row in conn.execute(
                text("""SELECT lot_id, sum(qty_signed) AS quantity
                        FROM stock_movement GROUP BY lot_id""")
            )
        }
    lines = []
    for name, cost in ITEMS.items():
        lot = _lot(work, week, name)
        there = Decimal(held[lot])
        if name == "TUBING" and work.centre.code == "DEMO-3":
            there = max(there - 7 - 2 * week, Decimal(0))
        lines.append(
            dict(item_id=work.id(f"item/{name}"), lot_id=lot, observed=f"{there:f}",
                 unit_cost=dict(minor=cost, currency="INR"))
        )  # fmt: skip
    body = CountRequest.model_validate(dict(counted_at=now(), lines=lines))
    record_count(*work["nurse"], uuid4(), body, POLICY)


def _past_day(work: Work, week: int, day: date) -> None:
    if day.weekday() == 0:
        _supplies(work, week, day)
        if week == 0:
            _reuse(work)
    # Nobody starts before the water was read.
    _read(work, str(work.random.randint(18, 34)), _counter(work, day))
    _roster(work, day)
    for shift in SHIFTS:
        _staff(work, day, shift)
    if chance(work, work.centre.breaks):
        _break(work)
    for n, view in enumerate(read_roster(*work["nurse"], day).sessions):
        if chance(work, work.centre.missed):
            reason = _one_of(work, STAYED_AWAY)
            _miss(work, view, reason)
            # At a centre that loses many patients, not everybody is called.
            _call(work, view, work.centre.missed < 10 or chance(work, 80), reason)
        else:
            _treat(work, week, view, n, early=work.centre.shortened)
    if day.weekday() == 5:
        _count(work, week)


def _invoices(work: Work, days: list[date]) -> None:
    """Most services are billed. Some are late, and some are wrong."""
    access, subject, binding = work["billing"]
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows: Any = conn.execute(
            text("""SELECT r.payload->>'source_booking_id' AS booking,
                           (r.payload->>'service_date')::date AS day,
                           d.ownership
                    FROM care_session s
                    JOIN import_row r ON r.batch_id = s.batch_id AND r.line = s.line
                    JOIN service_disposition d ON d.session_id = s.id
                    WHERE s.state IN ('completed', 'shortened')
                    ORDER BY 2, 1""")
        ).all()
    lines = []
    for row in rows:
        if row.ownership is None or chance(work, 6):
            continue
        ownership, amount = row.ownership, PRICES[row.ownership]
        if chance(work, 5):
            # A repeated dialyzer that was billed as a first one.
            ownership = "FIRST" if ownership == "REPEAT" else "REPEAT"
            amount = PRICES[ownership]
        lines.append(
            InvoiceLine(source="DEMO-BILLING", line_ref=f"INV-{row.booking}",
                        revision=1, source_booking_id=row.booking,
                        service_date=row.day, code=f"HD-{ownership}",
                        amount_minor=amount, currency="INR", ownership=ownership)
        )  # fmt: skip
    for at in range(0, len(lines), 400):
        import_invoices(
            access, subject, binding, uuid4(),
            InvoiceImport(occurred_at=now(), lines=tuple(lines[at : at + 400])), TERMS,
        )  # fmt: skip
    for day in days:
        compare_day(
            access, subject, binding, uuid4(),
            CompareRequest(occurred_at=now(), service_date=day), TERMS,
        )  # fmt: skip


def _reports(work: Work, monday: date) -> None:
    for back in range(work.weeks, 0, -1):
        made_now = revise_digest(
            *work["manager"], uuid4(), monday - timedelta(days=7 * back),
            RevisionRequest(requested_at=now(), previous_revision=0,
                            reason="demonstration"),
        )  # fmt: skip
        if back > 2:
            continue
        drafted = draft_briefing(
            *work["manager"], StandIn(), uuid4(), made_now.result.digest.digest_id,
            BriefingRequest(requested_at=now()),
        ).result.briefing  # fmt: skip
        # Last week's text still waits for somebody.
        if back == 2:
            decide_briefing(
                *work["manager"], uuid4(), drafted.briefing_id,
                BriefingDecisionRequest(decided_at=now(), verdict="approve",
                                        reason="compared_with_the_report"),
            )  # fmt: skip


def _months(work: Work) -> None:
    """The totals that the manager types. All are made up, like everything here."""
    centre, some = work.centre, work.random
    access, subject, binding = work["manager"]
    people = len(work.patients)
    for back, month in enumerate(read_months(access, subject, binding).months[:4]):
        if back == 0 and not centre.typed_last:
            continue
        catheters = round(people * centre.catheters / 100)
        tested, staff, complaints = people - some.randint(0, 3), 14, some.randint(1, 5)
        lab = centre.lab_tests
        record_month(
            access, subject, binding, uuid4(), month,
            MonthRequest(
                recorded_at=now(), previous_revision=0,
                totals=MonthTotals(
                    patients=people, catheter_patients=catheters,
                    adequacy_tested=tested,
                    adequacy_met=min(
                        tested,
                        round(tested * (centre.adequate + some.randint(-5, 5)) / 100),
                    ),
                    haemoglobin_tested=tested,
                    haemoglobin_met=round(tested * some.randint(52, 74) / 100),
                    catheter_days=catheters * 30,
                    infections=int(centre.infected and back < 2),
                    complications=some.randint(1, 6), admissions=some.randint(0, 3),
                    deaths=int(some.random() < 0.15),
                    lab_water_tests=lab, lab_water_passed=lab, staff=staff,
                    staff_trained=round(staff * centre.trained / 100),
                    complaints=complaints,
                    complaints_closed=complaints - (some.random() < 0.4),
                ),
            ),
        )  # fmt: skip


def _today(work: Work, day: date) -> None:
    """An open day: some sessions are over, some run, and some are still to come."""
    week = work.weeks
    code, nurse, manager = work.centre.code, work["nurse"], work["manager"]
    _read(work, "24", _counter(work, day))
    _roster(work, day)
    sessions = read_roster(*nurse, day).sessions
    first = [view for view in sessions if view.shift_code == SHIFTS[0]]
    for n, view in enumerate(first[:4]):
        _treat(work, week, view, n, finish=n < 2)
    missed = first[4]
    _miss(work, missed)
    _call(work, missed, done=False)
    # Before Monday's delivery the kits can run low too. Every gap needs an owner.
    kit = work.id("kit")
    seen = read_shift(*nurse, day, SHIFTS[1], kit).gaps
    gaps = ["staff_short", *(gap for gap in seen if not gap.startswith("staff_"))]
    record_check(
        *nurse, uuid4(), day, SHIFTS[1],
        CheckRequest(
            checked_at=now(), previous_revision=0, recipe_id=kit,
            staff=StaffCount(present=2, needed=3),
            tasks=tuple(
                TaskRequest(kind="gap", reason=gap,
                            owner_id=manager[2].scope.principal_id,
                            due_at=now() + timedelta(hours=2))
                for gap in gaps
            ),
        ),
    )  # fmt: skip
    # At one centre the water is over its limit, which stops the loop.
    if code == "DEMO-4":
        _read(work, "62", _counter(work, day) + 40)


def _extras(works: dict[str, Work], day: date) -> None:
    """One example of each other list."""
    first, second, third = (works[f"DEMO-{n}"] for n in (1, 2, 3))
    add_walk_in(
        *first["manager"], uuid4(),
        WalkInRequest(recorded_at=now(), service_date=day, shift_code=SHIFTS[1],
                      patient_ref="SYN-VISITOR-1", booked_service="HD",
                      payer_code="SELF", reason="travels"),
    )  # fmt: skip
    open_fault(
        *second["technician"], uuid4(), second.id("power-meter"),
        FaultRequest(observed_at=now(), reason="display_dark",
                     owner_id=BY_LOGIN["technician"].id,
                     due_at=now() + timedelta(hours=6)),
    )  # fmt: skip
    hold_lot(
        *second["nurse"], uuid4(), _lot(second, 0, "SALINE"),
        StockHoldRequest(held_at=now(), reason="box_wet"),
    )  # fmt: skip
    send_transfer(
        *first["nurse"], uuid4(),
        SendRequest(sent_at=now(), lot_id=_lot(first, first.weeks, "TUBING"), quantity="10",
                    to_site_id=third.centre.id, to_entity_id=third.centre.entity),
    )  # fmt: skip
    cases = read_cases(*third["manager"]).cases
    request_adjustment(
        *third["nurse"], uuid4(), cases[0].case_id,
        AdjustmentRequest(requested_at=now(), cause="not_recorded_when_used",
                          evidence_ref="NOTE-DEMO-1"),
    )  # fmt: skip
    # A bill with its photo waits for a second person.
    kept = keep_file(*first["billing"], uuid4(), now(), dot())
    evidence = kept.result.evidence.evidence_id
    request_expense(
        *first["billing"], uuid4(),
        ExpenseRequest(
            requested_at=now(), source_ref="BILL-DEMO-1", category="maintenance",
            amount_minor=125_000, currency="INR", evidence_ref="BILL-DEMO-1",
            facts=ExpenseFacts(supplier="Made-up Pump Service", billed_on=day,
                               asset_ref="RO-1", evidence_id=evidence),
        ),
        BILLS,
    )  # fmt: skip
    rate = read_rates(*first["billing"], TERMS).rates[0]
    request_change(
        *first["billing"], uuid4(), rate.rate_id,
        RatePrice(requested_at=now(), amount_minor=260_000,
                  source_ref="LETTER-DEMO-1", effective_from=day + timedelta(days=7)),
    )  # fmt: skip
    keeper = first["warehouse"]
    for tag, kind, state in (
        ("SCN-DEMO-1", "scanner", "in_use"), ("SCN-DEMO-2", "scanner", "spare"),
        ("TAB-DEMO-1", "tablet", "in_use"), ("PRN-DEMO-1", "printer", "spare"),
    ):  # fmt: skip
        change_hardware(
            *keeper, uuid4(), "add",
            HardwareRequest.model_validate(
                dict(recorded_at=now(), asset_tag=tag, kind=kind, state=state)
            ),
            now(),
        )  # fmt: skip
    change_hardware(
        *first["nurse"], uuid4(), "report",
        HardwareFault(recorded_at=now(), asset_tag="SCN-DEMO-1", fault_at=now(),
                      diagnosis="does_not_read"),
        now(),
    )  # fmt: skip
    enrol_phone(
        *first["manager"], uuid4(),
        PhoneRequest(enrolled_at=now(), number="+919800000001",
                     person_id=BY_LOGIN["nurse"].id),
    )  # fmt: skip
    label = {"serial": {"value": "SYN-1-0001", "confidence": 0.62}}
    read_photo(
        *first["nurse"], StandIn(), uuid4(), now(), "label", hide(dot(), "label", label)
    )
    for ago in (14, 9, 4):
        value = {"value": {"value": "24", "confidence": 0.96}, "unit": "ppm"}
        take_image(
            *first["nurse"], StandIn(), cameras(), uuid4(), "ro-display",
            now() - timedelta(minutes=ago), hide(dot(), "meter", value),
        )  # fmt: skip
    request_access(
        *first["admin2"], uuid4(),
        AccessRequest(requested_at=now(), account="newcomer-only-in-this-demo",
                      person_name="Newcomer Demo", role="capture", starts_at=now(),
                      expires_at=now() + timedelta(days=30), reason="new_nurse"),
    )  # fmt: skip
    request_place(
        *first["admin2"], uuid4(),
        PlaceRequest(
            requested_at=now(), place_name="Gorse (made up)",
            site=NewSite(code="DEMO-6", region_code="made-up", timezone=ZONE),
            entity="new", entity_code="DEMO-6-CARE", reason="sixth_centre",
        ),
    )  # fmt: skip


def _move(admin: Engine, first: int, since: datetime, days: int) -> None:
    """Give everything that was just written its place in the past."""
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run("SET LOCAL row_security = off")
        found: Any = run(
            """SELECT c.table_name, array_agg(c.column_name::text)
               FROM information_schema.columns c
               JOIN information_schema.tables t USING (table_schema, table_name)
               WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
                 AND c.data_type = 'timestamp with time zone' AND c.is_generated = 'NEVER'
               GROUP BY 1"""
        ).all()
        for table, columns in found:
            if table in STILL:
                continue
            sets = ", ".join(
                f"{c} = CASE WHEN isfinite({c}) AND {c} >= %(since)s"
                f" THEN {c} - %(back)s ELSE {c} END"
                for c in columns
            )
            if table == "observation":
                # The date on site follows from the moment.
                sets += (
                    ", business_date = CASE WHEN occurred_at >= %(since)s"
                    " THEN business_date - %(days)s ELSE business_date END"
                )
            run(
                f"UPDATE public.{table} SET {sets}"
                " WHERE xmin::text::bigint >= %(first)s AND ("
                + " OR ".join(f"{c} >= %(since)s" for c in columns)
                + ")",
                dict(since=since, back=timedelta(days=days), days=days, first=first),
            )


def _stretch(admin: Engine, day: date) -> None:
    """Give the sessions and repairs of a past day the hours that they take.

    All of it was written within seconds. The times stay on the same day, apart
    from a long repair.
    """
    repairs = {centre.id: centre.repair for centre in CENTRES}
    morning = datetime.combine(day, datetime.min.time(), ZoneInfo(ZONE))
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run("SET LOCAL row_security = off")
        events: Any = run(
            """SELECT e.id, e.event_id, e.session_id, e.kind, r.payload->>'shift_code' AS shift,
                      u.event_id AS used
               FROM session_event e
               JOIN care_session s ON (s.operator_id, s.id) = (e.operator_id, e.session_id)
               JOIN import_row r ON (r.operator_id, r.batch_id, r.line)
                    = (s.operator_id, s.batch_id, s.line)
               LEFT JOIN serial_use u ON (u.operator_id, u.session_id)
                    = (s.operator_id, s.id)
               WHERE r.payload->>'service_date' = %s
                 AND e.kind IN ('started', 'completed', 'shortened')
               ORDER BY e.session_id, e.ordinal""",
            (day.isoformat(),),
        ).all()
        moved: list[tuple[datetime, UUID]] = []
        begins: dict[UUID, datetime] = {}
        for event in events:
            chosen = random.Random(str(event.session_id))
            start = morning + timedelta(
                hours=7 if event.shift == SHIFTS[0] else 13,
                minutes=chosen.randint(0, 40),
            )
            if event.kind == "started":
                at = begins[event.session_id] = start
                if event.used:
                    moved.append((at + timedelta(minutes=8), event.used))
            else:
                # Some full sessions still end some minutes too soon.
                full = chosen.choices((245, 232), (92, 8))[0] + chosen.randint(-4, 5)
                early = chosen.randint(120, 215)
                at = start + timedelta(
                    minutes=early if event.kind == "shortened" else full
                )
            run(
                "UPDATE session_event SET observed_at = %s WHERE id = %s",
                (at, event.id),
            )
            moved.append((at, event.event_id))
        faults: Any = run(
            """SELECT id, site_id, return_event_id FROM asset_fault
               WHERE return_event_id IS NOT NULL
                 AND timezone(%s, opened_at)::date = %s""",
            (ZONE, day),
        ).all()
        for fault in faults:
            chosen = random.Random(str(fault.id))
            opened = morning + timedelta(hours=8, minutes=chosen.randint(0, 90))
            most = repairs[fault.site_id]
            back = opened + timedelta(minutes=60 * chosen.uniform(most / 5, most))
            run(
                "UPDATE asset_fault SET opened_at = %s, due_at = %s WHERE id = %s",
                (opened, opened + timedelta(hours=6), fault.id),
            )
            moved.append((opened, fault.id))
            moved.append(
                (min(back, now() - timedelta(minutes=5)), fault.return_event_id)
            )
        for at, event_id in moved:
            run(
                """UPDATE observation SET occurred_at = %(at)s,
                       business_date = timezone(site_timezone, %(at)s)::date
                   WHERE event_id = %(event)s""",
                {"at": at, "event": event_id},
            )
        # Not every call is made in time.
        run(
            """UPDATE follow_up SET created_at = due_at + interval '1 hour' * (1 + n %% 9)
               FROM (SELECT f.link_id AS link, f.revision AS last,
                            abs(hashtext(f.link_id::text)) AS n FROM follow_up f) x
               WHERE (link_id, revision) = (x.link, x.last) AND state = 'done'
                 AND x.n %% 7 = 0 AND created_at <= due_at
                 AND timezone(%s, created_at)::date = %s""",
            (ZONE, day),
        )
        # The shift is over, so somebody dealt with its gaps.
        run(
            """UPDATE handover_task SET closed_event_id = check_id, outcome = 'covered'
               WHERE service_date = %s AND closed_event_id IS NULL""",
            (day,),
        )


def build(
    admin: Engine,
    runtime: Engine,
    role: str,
    say: Callable[[str], None],
    weeks: int = 8,
) -> None:
    with admin.begin() as conn:
        if conn.exec_driver_sql("SELECT EXISTS (SELECT FROM operator)").scalar_one():
            raise RuntimeError("Only an empty database can become the demonstration")
        grants = Path("db/grants/application.sql").read_text(encoding="utf-8")
        conn.exec_driver_sql(grants.replace("{role}", role))
        # No screen makes a kit yet. This right ends with the preparation.
        conn.exec_driver_sql(f"GRANT INSERT ON kit_recipe, recipe_component TO {role}")
    _places(admin)
    access = Access(
        runtime,
        ISSUER,
        (),
        FixedRoles(),
        from_database=True,
        patients=PatientKeys(synthetic=True),
    )
    store = Catalogue(runtime)
    works = {}
    for centre in CENTRES:
        bindings = {}
        for person in PEOPLE:
            (bindings[person.login],) = (
                b for b in access.held(str(person.id)) if b.scope.site_id == centre.id
            )
        works[centre.code] = Work(
            centre, access, store, bindings, random.Random(centre.code),
            tuple(f"SYN-{centre.code[-1]}-P{n:02d}" for n in range(1, 25)),
            weeks=weeks,
        )  # fmt: skip
    today = now().astimezone(ZoneInfo(ZONE)).date()
    monday = today - timedelta(days=today.weekday())
    start = monday - timedelta(days=7 * weeks)
    days = [start + timedelta(days=n) for n in range((today - start).days)]
    with ThreadPoolExecutor(len(works)) as pool:

        def everywhere(step: Callable[[Work], None]) -> None:
            for done in [pool.submit(step, work) for work in works.values()]:
                done.result()

        def in_the_past(day: date, step: Callable[[Work], None]) -> None:
            with admin.begin() as conn:
                first: int = conn.exec_driver_sql(
                    "SELECT pg_current_xact_id()::text::bigint"
                ).scalar_one()
            since = now() - timedelta(seconds=2)
            everywhere(step)
            _move(admin, first, since, (today - day).days)
            _stretch(admin, day)

        for day in days:
            week = (day - start).days // 7
            if day.weekday() < 6:
                in_the_past(day, lambda work, w=week, d=day: _past_day(work, w, d))
            if day.weekday() == 6:
                say(f"Week of {day - timedelta(days=6)} is ready.")
        if today.weekday() == 0:
            everywhere(lambda work: _supplies(work, weeks, today))
        everywhere(lambda work: _invoices(work, days))
        everywhere(lambda work: _reports(work, monday))
        everywhere(_months)
        everywhere(lambda work: _today(work, today))
        everywhere(lambda work: _roster(work, today + timedelta(days=1)))
    _extras(works, today)
    with admin.begin() as conn:
        conn.exec_driver_sql(
            f"REVOKE INSERT ON kit_recipe, recipe_component FROM {role}"
        )
    say("Five made-up centres are ready.")
