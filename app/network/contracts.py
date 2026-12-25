"""Wire contract for the view over all centres, version 1. It names no patient."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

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


class Network(Model):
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


class NetworkCare(Model):
    """The same centres and periods as in `Network`. `typed` follows `months`."""

    as_of: datetime
    definitions: Literal["awaiting_approval", "approved"]
    weeks: tuple[Period, ...]
    months: tuple[Period, ...]
    total: CareTrend
    centres: tuple[CareCentre, ...]
