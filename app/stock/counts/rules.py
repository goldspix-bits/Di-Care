"""Decide why a counted difference needs review, without any storage."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Reason = Literal[
    "quantity",
    "value",
    "repeat_cause",
    "unexplained_repeat",
    "missing_cost",
    "missing_threshold",
]

QUANTITY_LIMIT = Decimal(5)
REPEAT_DAYS = 28


class VariancePolicy(BaseModel):
    """The site's approved values. There is no default threshold."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    value_threshold_minor: Annotated[int, Field(ge=0, lt=2**63)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    review_days: Annotated[int, Field(ge=1, le=90)] = 7


class CentreVariance(VariancePolicy):
    """What one centre approved. It never applies to another one."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=False)

    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None = None


@dataclass(frozen=True)
class Variance:
    expected: Decimal
    observed: Decimal
    unit_cost_minor: int | None
    cause: str | None
    day: date

    @property
    def delta(self) -> Decimal:
        return self.observed - self.expected

    @property
    def exposure_minor(self) -> Decimal | None:
        """An estimate for ranking a review. It is not a loss or a saving."""
        if self.unit_cost_minor is None:
            return None
        # The default precision would round a long quantity times a long cost.
        return Context(prec=60).multiply(abs(self.delta), self.unit_cost_minor)


@dataclass(frozen=True)
class Prior:
    """An earlier case for the same item. A null cause is not yet confirmed."""

    day: date
    cause: str | None


def assess(
    line: Variance, history: Iterable[Prior], policy: VariancePolicy | None
) -> tuple[Reason, ...]:
    """Return every reason that applies. No reason means no case."""
    if line.delta == 0:
        return ()
    found: list[Reason] = []
    if abs(line.delta) > QUANTITY_LIMIT:
        found.append("quantity")
    exposure = line.exposure_minor
    if (
        exposure is not None
        and policy is not None
        and exposure > 0
        and exposure >= policy.value_threshold_minor
    ):
        found.append("value")
    recent = [p for p in history if 0 <= (line.day - p.day).days <= REPEAT_DAYS]
    if any(p.cause is not None and p.cause == line.cause for p in recent):
        found.append("repeat_cause")
    if any(p.cause is None or line.cause is None for p in recent):
        found.append("unexplained_repeat")
    if exposure is None:
        found.append("missing_cost")
    if policy is None:
        found.append("missing_threshold")
    return tuple(found)
