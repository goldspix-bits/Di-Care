"""Wire contract for the view over all centres, version 1. It names no patient."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.finance.comparison.rules import Reason
from app.monthly.contracts import MonthRecord
from app.sessions.contracts import Model

CONTRACT_VERSION = "1.0.0"
ActionKind = Literal[
    "loop_held",
    "fault_late",
    "follow_up_late",
    "follow_up_missing",
    "reading_missing",
    "invoice_late",
    "invoice_differs",
    "stock_late",
    "expense_waits",
    "stock_correction_waits",
    "scans_low",
    "handover_late",
]


class Money(Model):
    """Sums of one currency. Currencies are never added together."""

    currency: str
    # What the agreed rates say, and what was invoiced.
    expected_minor: int
    invoiced_minor: int
    # Sessions with a price whose invoice is late.
    late_minor: int
    # Of the invoices that differ: too little and too much, never set off.
    under_minor: int
    over_minor: int
    # Approved expenses, less those taken back.
    expenses_minor: int


class Used(Model):
    """What a counter added up, such as kWh or machine hours."""

    kind: str
    unit: str
    amount: Decimal


class Figures(Model):
    """One centre, or the sum of all, in one period. No booking means `centres` 0."""

    centres: int
    booked: int
    delivered: int
    missed: int
    cancelled: int
    # Delivered sessions in which each dialyzer was scanned, and those with none.
    scanned: int
    unrecorded: int
    # Stations times the days with care. Divide `delivered` by it.
    station_days: int
    fault_hours: Decimal
    billing_matched: int
    billing_differs: int
    billing_late: int
    billing_unknown: int
    money: tuple[Money, ...]
    used: tuple[Used, ...]


class Period(Model):
    """`complete` is false while the period still runs."""

    start: date
    end: date
    complete: bool


class Trend(Model):
    """In the order of the periods."""

    weeks: tuple[Figures, ...]
    months: tuple[Figures, ...]


class Centre(Model):
    site_id: UUID
    entity_id: UUID | None
    name: str
    trend: Trend
    # The last record of a session here. A centre can only be judged up to then.
    last_recorded_at: datetime | None


class Amount(Model):
    currency: str
    amount_minor: int


class Action(Model):
    """Something that waits at one centre. The list is in order of priority."""

    kind: ActionKind
    priority: Literal["safety", "money", "routine"]
    site_id: UUID
    entity_id: UUID | None
    count: int
    # When the first of these was or is due. Null means no fixed time.
    due_at: datetime | None
    amounts: tuple[Amount, ...]
    # The share of scanned sessions in the last full week and in the one before.
    percent: Decimal | None = None
    percent_before: Decimal | None = None
    # Named by the task itself, or those who hold the role that has to act.
    owners: tuple[str, ...]
    owner_by: Literal["task", "role"]


class Prepared(Model):
    """For a job that keeps the figures ready. A live page only sets `waiting`."""

    # The oldest figures of a centre on this page.
    oldest_at: datetime | None = None
    # Centres that are not on this page, because their figures are not ready, or because
    # another week or month has begun there.
    waiting: int = 0


class Network(Prepared):
    as_of: datetime
    # Scans are low at or below this share, in percent.
    scan_target: int
    weeks: tuple[Period, ...]
    months: tuple[Period, ...]
    total: Trend
    centres: tuple[Centre, ...]
    actions: tuple[Action, ...]


# A typed reason never leaves its centre, because it can name somebody.
Cause = Literal[
    "travel",
    "unwell",
    "hospital",
    "cost",
    "family_or_work",
    "low_pressure",
    "access",
    "clotted",
    "machine",
    "water",
    "staff",
    "asked",
    "did_not_come",
    "other",
]


class CauseCount(Model):
    state: Literal["missed", "shortened", "cancelled"]
    cause: Cause
    count: int


class CareFigures(Model):
    """Care, people and safety of one centre, or of all, in one period."""

    centres: int
    booked: int
    delivered: int
    shortened: int
    missed: int
    cancelled: int
    # Delivered sessions with a start and an end, and those of at least four hours.
    timed: int
    four_hours: int
    minutes: int
    causes: tuple[CauseCount, ...]
    # People with a booking, and those who missed at least one. No name and no ID.
    patients: int
    patients_missed: int
    # One person in one full week, and those with three or more bookings in it.
    patient_weeks: int
    patient_weeks_three: int
    # Missed, shortened and cancelled sessions, and what became of them.
    lost: int
    followed: int
    closed: int
    closed_in_time: int
    rebooked: int
    # Shifts with a booking, those that were checked, and those short of staff.
    shifts: int
    shifts_counted: int
    shifts_short: int
    staff_present: int
    staff_needed: int
    # Days with care, and those on which every water check was read.
    care_days: int
    water_days: int
    water_readings: int
    water_over: int
    holds: int
    holds_released: int
    hold_hours: Decimal
    station_hours: Decimal
    fault_hours: Decimal
    repairs: int
    repair_hours: Decimal
    # Uses of a dialyzer: all, those after the first, and those after the fifth.
    uses: int
    reuses: int
    uses_over_five: int
    reuse_tests: int
    reuse_tests_failed: int


class CareTrend(Model):
    weeks: tuple[CareFigures, ...]
    months: tuple[CareFigures, ...]


class CareCentre(Model):
    site_id: UUID
    entity_id: UUID | None
    name: str
    stations: int
    trend: CareTrend
    # What the centre typed for a month. Null means that nothing was typed yet.
    typed: tuple[MonthRecord | None, ...]


class NetworkCare(Prepared):
    """The same centres and periods as in `Network`. `typed` follows `months`."""

    as_of: datetime
    definitions: Literal["awaiting_approval", "approved"]
    weeks: tuple[Period, ...]
    months: tuple[Period, ...]
    total: CareTrend
    centres: tuple[CareCentre, ...]


class PayerMoney(Model):
    """Delivered sessions of one payer that have an agreed rate, in one currency."""

    payer: str
    currency: str
    sessions: int
    expected_minor: int
    late_minor: int
    under_minor: int
    over_minor: int


class ReasonCount(Model):
    """Why an invoice differs from the care. One invoice can have several."""

    reason: Reason
    count: int


class MoneyFigures(Model):
    payers: tuple[PayerMoney, ...]
    reasons: tuple[ReasonCount, ...]
    # Sessions without an agreed rate or a scan. Nobody can say what they are worth.
    without_price: int


class MoneyTrend(Model):
    weeks: tuple[MoneyFigures, ...]
    months: tuple[MoneyFigures, ...]


class LateMoney(Model):
    """What is not invoiced today, by the days since the invoice was due."""

    days: Literal["to_7", "to_30", "over_30"]
    currency: str
    sessions: int
    amount_minor: int


class MoneyCentre(Model):
    site_id: UUID
    entity_id: UUID | None
    name: str
    trend: MoneyTrend
    late: tuple[LateMoney, ...]


class NetworkMoney(Prepared):
    """The same centres and periods as in `Network`. Add the centres for a total."""

    as_of: datetime
    weeks: tuple[Period, ...]
    months: tuple[Period, ...]
    centres: tuple[MoneyCentre, ...]


class SupplyFigures(Model):
    """Stock and repairs of one centre, or of all, in one period."""

    # Days with a booking on which the stock at the start of the day is known, and
    # those on which it did not cover the bookings.
    stock_days: int
    short_days: int
    # Repairs that were finished, and those before the time that was set for them.
    repairs: int
    repairs_in_time: int


class SupplyTrend(Model):
    weeks: tuple[SupplyFigures, ...]
    months: tuple[SupplyFigures, ...]


class SupplyItem(Model):
    """`usable` is null when the stock is not known. That is never zero."""

    code: str
    base_unit: str
    usable: Decimal | None
    # What sessions took in the last 28 full days, and the days with care in them.
    used: Decimal
    care_days: int
    # Every kit in use contains it, so each session needs it.
    essential: bool
    # In the last 28 full days, as in `SupplyFigures`.
    short_days: int


class ExpiringLot(Model):
    """Stock that is there and expires within 90 days, or already did."""

    item_code: str
    base_unit: str
    lot_code: str
    expiry: date
    quantity: Decimal
    # From the last count that gave a cost. Null means that none did.
    value_minor: int | None
    currency: str | None
    on_hold: Annotated[
        bool,
        Field(
            exclude_if=lambda v: not v,
            description="Nobody may issue it or send it to another centre. An expired"
            " lot on hold has this set, because its status is only expired. Not there"
            " means no hold",
        ),
    ] = False


class UnsureLot(Model):
    """Stock that can expire within 90 days, or already did, if any of it is left."""

    item_code: str
    lot_code: str
    # Null if nobody knows it.
    expiry: date | None


class Machine(Model):
    """A station or another device with a fault in the last 90 days, or one now."""

    name: str | None
    faults: int
    repairs: int
    repair_hours: Decimal
    # Set while it is out of use.
    open_since: datetime | None
    due_at: datetime | None


class SupplyCentre(Model):
    site_id: UUID
    entity_id: UUID | None
    name: str
    today: date
    trend: SupplyTrend
    items: tuple[SupplyItem, ...]
    expiring: tuple[ExpiringLot, ...]
    machines: tuple[Machine, ...]
    expiring_unknown: Annotated[
        tuple[UnsureLot, ...],
        Field(
            exclude_if=lambda v: not v,
            description="Lots that can expire within 90 days, or already did, and whose"
            " amount or date is not known, for example while a count and the record"
            " differ. They are not in `expiring`. Not there means none",
        ),
    ] = ()


class NetworkSupply(Prepared):
    """The same centres and periods as in `Network`."""

    as_of: datetime
    weeks: tuple[Period, ...]
    months: tuple[Period, ...]
    total: SupplyTrend
    centres: tuple[SupplyCentre, ...]


class LotAt(Model):
    """One item with this lot code at one centre. It counts, and names no patient."""

    site_id: UUID
    entity_id: UUID | None
    name: str
    item_code: str
    base_unit: str
    expiry: date | None
    status: Literal["usable", "held", "expired", "unknown"]
    on_hand: Decimal | None
    sessions: int
    patients: int
    first_day: date | None
    last_day: date | None
    on_hold: Annotated[
        bool,
        Field(
            exclude_if=lambda v: not v,
            description="Nobody may use it until somebody lifts the hold. `status` says"
            " only `expired` for a lot on hold that expired. Not there means no hold",
        ),
    ] = False
    amount_unknown: Annotated[
        bool,
        Field(
            exclude_if=lambda v: not v,
            description="The last count found another amount than `on_hand`, so some can"
            " be left although it says zero. Not there means that nothing says so",
        ),
    ] = False


class LotSearch(Model):
    as_of: datetime
    lot_code: str
    found: tuple[LotAt, ...]
