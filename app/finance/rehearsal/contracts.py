"""Wire contract for exercises with made-up money, version 1."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field

from app.sessions.contracts import Model

CONTRACT_VERSION = "1.0.0"
Ref = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,79}$")]
Paise = Annotated[int, Field(strict=True, ge=0, le=10**12)]
Basis = Literal["billed", "collected"]
Kind = Literal["discount", "deduction", "written_off", "still_due"]


class ShareRate(Model):
    """The partner's share in hundredths of a percent. The last day is included."""

    share_bp: Annotated[int, Field(strict=True, ge=0, le=10_000)]
    valid_from: date
    valid_to: date | None = None


class ShareCharge(Model):
    ref: Ref
    revision: Annotated[int, Field(strict=True, ge=1)] = 1
    service_date: date
    amount_minor: Paise


class ShareCollection(Model):
    ref: Ref
    charge_ref: Ref
    amount_minor: Paise


class ShareDifference(Model):
    """What somebody found out about a part that was not collected."""

    ref: Ref
    charge_ref: Ref
    kind: Kind
    amount_minor: Paise


class ShareExercise(Model):
    basis: Basis
    rates: Annotated[tuple[ShareRate, ...], Field(min_length=1, max_length=50)]
    charges: Annotated[tuple[ShareCharge, ...], Field(min_length=1, max_length=500)]
    collections: Annotated[tuple[ShareCollection, ...], Field(max_length=500)] = ()
    differences: Annotated[tuple[ShareDifference, ...], Field(max_length=500)] = ()


class ShareLine(Model):
    """`unresolved_minor` is billed, but neither collected nor explained."""

    charge_ref: str
    revision: int
    billed_minor: int
    collected_minor: int
    explained_minor: int
    unresolved_minor: int
    share_bp: int | None
    billed_share_minor: int | None
    collected_share_minor: int | None
    problem: Literal["no_rate", "more_than_billed"] | None


class ShareOutcome(Model):
    synthetic: Literal[True] = True
    basis: Basis
    lines: tuple[ShareLine, ...]
    repeated: int
    billed_minor: int
    collected_minor: int
    unresolved_minor: int
    billed_share_minor: int
    collected_share_minor: int
    # By the basis of the contract, without the lines that have a problem.
    share_minor: int
    complete: bool


class PackageMove(Model):
    """A payment or refund has an amount. A session has none."""

    ref: Ref
    kind: Literal["payment", "session", "refund"]
    on: date
    amount_minor: Paise | None = None


class PackageExercise(Model):
    sessions: Annotated[int, Field(strict=True, ge=1, le=500)]
    price_minor: Annotated[int, Field(strict=True, ge=1, le=10**12)]
    sold_on: date
    expires_on: date
    as_of: date
    moves: Annotated[tuple[PackageMove, ...], Field(max_length=1000)] = ()


class PackageProblem(Model):
    ref: str
    problem: Literal[
        "before_the_sale", "after_expiry", "no_session_left", "more_than_unused"
    ]


class PackageOutcome(Model):
    """A move with a problem is not counted."""

    synthetic: Literal[True] = True
    used: int
    left: int
    expired: int
    paid_minor: int
    refunded_minor: int
    # What the used sessions are worth, and what the patient paid beyond that.
    used_value_minor: int
    deposit_minor: int
    owed_minor: int
    repeated: int
    problems: tuple[PackageProblem, ...]
