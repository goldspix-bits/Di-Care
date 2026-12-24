"""Search the audit in the name of an auditor. The database checks that role again."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text

from app.audit.contracts import AuditPage, AuditRow
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused

SHOWN = 100
USUAL = timedelta(days=7)
LONGEST = timedelta(days=92)

_SEARCH = text("""
    SELECT * FROM public.search_audit(:since, :until, :person, :object, :patient,
        :refused, :before_at, :before_source, :before_id, :wanted)
""")


def _next(row: Any) -> str:
    return f"{row.recorded_at.astimezone(UTC).isoformat()}|{row.source}|{row.audit_id}"


def _before(value: str | None) -> tuple[datetime | None, str | None, int | None]:
    if value is None:
        return None, None, None
    try:
        at, source, number = value.split("|")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None or source not in ("read", "command"):
            raise ValueError
        found = int(number)
        if not 0 < found < 2**63:
            raise ValueError
        return moment, source, found
    except ValueError as exc:
        raise Refused(422, "invalid_page", ("before",)) from exc


def search(
    access: Access,
    subject: str,
    binding: Binding,
    since: datetime | None,
    until: datetime | None,
    person: UUID | None,
    object_ref: str | None,
    patient: UUID | None,
    refused_only: bool,
    before: str | None,
) -> AuditPage:
    access.read(subject, binding, "audit.search")
    end = until or datetime.now(UTC)
    start = since or end - USUAL
    if not timedelta(0) < end - start <= LONGEST:
        raise Refused(422, "invalid_period", ("since", "until"))
    at, source, number = _before(before)
    with scoped_transaction(access.engine, binding.scope) as conn:
        found = conn.execute(
            _SEARCH,
            dict(
                since=start, until=end, person=person, object=object_ref,
                patient=patient, refused=refused_only, before_at=at,
                before_source=source, before_id=number, wanted=SHOWN + 1,
            ),
        ).all()  # fmt: skip
    rows = found[:SHOWN]
    return AuditPage(
        since=start,
        until=end,
        rows=tuple(
            AuditRow(
                recorded_at=row.recorded_at,
                kind=row.source,
                person=row.actor_id,
                operation=row.operation,
                object_ref=row.object_ref,
                decision=row.decision,
            )
            for row in rows
        ),
        next=_next(rows[-1]) if len(found) > SHOWN else None,
    )
