"""Keep the totals that a centre types once a month. A correction is a new revision."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.monthly.contracts import (
    MonthList,
    MonthRecord,
    MonthRequest,
    MonthResult,
    MonthTotals,
)
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

# Change this only when a clinician has signed the definitions in README.md.
DEFINITIONS: Literal["awaiting_approval", "approved"] = "awaiting_approval"
SHOWN = 6
FIELDS = tuple(MonthTotals.model_fields)
_TODAY = text("""
    SELECT timezone(timezone, clock_timestamp())::date AS today FROM public.site
""")
_ADD = text(f"""
    INSERT INTO public.month_total
        (operator_id, site_id, entity_id, id, month, revision, actor_id,
         {", ".join(FIELDS)})
    VALUES (:operator, :site, :entity, :event, :month, :revision, :actor,
            {", ".join(f":{name}" for name in FIELDS)})
""")
_LATEST = text("""
    SELECT DISTINCT ON (month) * FROM public.month_total
    WHERE month = ANY(:months) ORDER BY month, revision DESC
""")


@dataclass(frozen=True)
class Recorded:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: MonthResult
    created: bool


def full_months(today: date) -> tuple[date, ...]:
    """The newest first. The month that still runs is not one of them."""
    found, start = [], today.replace(day=1)
    for _ in range(SHOWN):
        start = (start - timedelta(days=1)).replace(day=1)
        found.append(start)
    return tuple(found)


def records_at(conn: Connection, months: Sequence[date]) -> dict[date, MonthRecord]:
    """The latest totals of the place that this transaction selected."""
    return {
        row["month"]: MonthRecord(
            month=row["month"],
            revision=row["revision"],
            totals=MonthTotals(**{name: row[name] for name in FIELDS}),
            recorded_at=row["created_at"],
            recorded_by=row["actor_id"],
        )
        for row in conn.execute(_LATEST, {"months": list(months)}).mappings()
    }


def read_months(access: Access, subject: str, binding: Binding) -> MonthList:
    access.read(subject, binding, "monthly.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        months = full_months(conn.execute(_TODAY).scalar_one())
        found = records_at(conn, months)
    return MonthList(
        definitions=DEFINITIONS,
        months=months,
        records=tuple(found[month] for month in months if month in found),
    )


def record_month(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    month: date,
    request: MonthRequest,
) -> Recorded:
    access.read(subject, binding, "monthly.record")
    scope = binding.scope
    values: dict[str, Any] = request.totals.model_dump()

    def write(conn: Connection) -> None:
        if month not in full_months(conn.execute(_TODAY).scalar_one()):
            raise Refused(422, "not_a_full_month", ("month",))
        last = records_at(conn, [month]).get(month)
        if (last.revision if last else 0) != request.previous_revision:
            raise Refused(409, "stale_revision", retry="after_refresh")
        try:
            conn.execute(
                _ADD,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    event=key,
                    month=month,
                    revision=request.previous_revision + 1,
                    actor=scope.principal_id,
                    **values,
                ),
            )
        except IntegrityError as exc:
            # Somebody else typed the same revision at the same moment.
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise Refused(409, "stale_revision", retry="after_refresh") from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, "monthly.recorded", request.recorded_at,
        {"month": month.isoformat(), **request.model_dump(mode="json")}, write,
    )  # fmt: skip
    with scoped_transaction(access.engine, scope) as conn:
        record = records_at(conn, [month])[month]
    return Recorded(MonthResult(receipt=to_receipt(receipt), record=record), created)
