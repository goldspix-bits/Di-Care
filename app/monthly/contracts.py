"""Wire contract for the totals that a centre types once a month, version 1.

They are counts for a whole centre. No field can hold a name or a reference.
"""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from app.sessions.contracts import CommandReceipt, Model

CONTRACT_VERSION = "1.0.0"

Total = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
# The second is a part of the first. Both are given, or neither.
PAIRS = (
    ("adequacy_tested", "adequacy_met"),
    ("haemoglobin_tested", "haemoglobin_met"),
    ("lab_water_tests", "lab_water_passed"),
    ("staff", "staff_trained"),
    ("complaints", "complaints_closed"),
    ("patients", "catheter_patients"),
)


class MonthTotals(Model):
    """Null means that nobody counted. It is never taken as zero."""

    # People on regular dialysis here, and those who use a catheter.
    patients: Total | None = None
    catheter_patients: Total | None = None
    # People with a Kt/V result, and those above 1.4.
    adequacy_tested: Total | None = None
    adequacy_met: Total | None = None
    # People with a haemoglobin result, and those from 10 to 12 g/dL.
    haemoglobin_tested: Total | None = None
    haemoglobin_met: Total | None = None
    # One for each day and person with a catheter, and infections that came from it.
    catheter_days: Total | None = None
    infections: Total | None = None
    # Sessions with a serious complication, then admissions and deaths of patients.
    complications: Total | None = None
    admissions: Total | None = None
    deaths: Total | None = None
    # Laboratory tests of the water for bacteria and endotoxin.
    lab_water_tests: Total | None = None
    lab_water_passed: Total | None = None
    # Clinical staff, and those whose required training is up to date.
    staff: Total | None = None
    staff_trained: Total | None = None
    # Received in this month, and how many of those are closed.
    complaints: Total | None = None
    complaints_closed: Total | None = None

    @model_validator(mode="after")
    def parts_fit(self) -> "MonthTotals":
        for whole, part in PAIRS:
            all_of, some = getattr(self, whole), getattr(self, part)
            if whole == "patients":
                if some is not None and (all_of is None or some > all_of):
                    raise ValueError("catheter_patients is more than patients")
            elif (all_of is None) != (some is None):
                raise ValueError(f"Give both {whole} and {part}, or neither")
            elif all_of is not None and some > all_of:
                raise ValueError(f"{part} is more than {whole}")
        if (self.catheter_days is None) != (self.infections is None):
            raise ValueError("Give both catheter_days and infections, or neither")
        if all(value is None for value in self.__dict__.values()):
            raise ValueError("Give at least one total")
        return self


class MonthRequest(Model):
    """`previous_revision` is the revision that the person saw, or 0."""

    recorded_at: AwareDatetime
    previous_revision: Annotated[int, Field(strict=True, ge=0, lt=2**31)]
    totals: MonthTotals


class MonthRecord(Model):
    """The latest revision. Earlier ones are kept in the database."""

    month: date
    revision: int
    totals: MonthTotals
    recorded_at: datetime
    recorded_by: UUID


class MonthResult(Model):
    receipt: CommandReceipt
    record: MonthRecord


class MonthList(Model):
    """The full months that can be typed, the newest first, and what is there."""

    # A clinician has to approve what each total means before real use.
    definitions: Literal["awaiting_approval", "approved"]
    months: tuple[date, ...]
    records: tuple[MonthRecord, ...]
