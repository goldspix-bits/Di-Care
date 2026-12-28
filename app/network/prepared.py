"""The pages of the head office from figures that a job keeps ready.

The job and the live pages use the same code for the part of one centre and for the sum.
"""

import json
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.network import care, money, parts, rules, service, supply

Page = Literal["network", "care", "money", "supply"]
PAGES: dict[Page, Any] = {
    "network": service,
    "care": care,
    "money": money,
    "supply": supply,
}
# Raise it when a part changes its shape or its meaning.
FORMAT = 1
_FIGURES = text("SELECT * FROM public.network_figures(:page, :issuer, :subject)")
_KEEP = text("""
    INSERT INTO public.network_figure AS f
        (operator_id, site_id, entity_id, page, format, day, computed_at, body)
    VALUES (:operator, :site, :entity, :page, :format, :day, :at, CAST(:body AS jsonb))
    ON CONFLICT (operator_id, site_id, entity_key, page) DO UPDATE
    SET format = excluded.format, day = excluded.day,
        computed_at = excluded.computed_at, body = excluded.body
    WHERE f.computed_at <= excluded.computed_at
""")


def make(access: Access, subject: str, binding: Binding) -> None:
    """Make every page of one centre again, under the assignment of `subject`."""
    access.read(subject, binding, service.READ)
    scope = binding.scope
    for page, module in PAGES.items():
        with scoped_transaction(access.engine, scope) as conn:
            clock = conn.execute(service.NOW).one()
            body = parts.store(module.part(conn, binding, clock))
            conn.execute(
                _KEEP,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    page=page,
                    format=FORMAT,
                    day=clock.today,
                    at=clock.now,
                    body=json.dumps(body),
                ),
            )


def read(access: Access, subject: str, binding: Binding, page: Page) -> Any:
    """One page. Each centre needs its own valid assignment at this moment.

    A centre without figures for today's periods is not shown. The page counts it.
    """
    access.read(subject, binding, service.READ)
    allowed = {
        one.scope.assignment_id
        for one in access.allowed(
            [
                one
                for one in access.held(subject)
                if one.scope.operator_id == binding.scope.operator_id
            ],
            service.READ,
        )
    }
    with scoped_transaction(access.engine, binding.scope) as conn:
        clock = conn.execute(service.NOW).one()
        rows = [row for row in _rows(conn, access, subject, page) if row[0] in allowed]
    periods = rules.weeks(clock.today), rules.months(clock.today)
    ready = [
        row
        for row in rows
        if row.format == FORMAT
        and (rules.weeks(row.day), rules.months(row.day)) == periods
    ]
    module = PAGES[page]
    found = module.combine([parts.load(module.Part, row.body) for row in ready], clock)
    return found.model_copy(
        update={
            "oldest_at": min((row.computed_at for row in ready), default=None),
            "waiting": len(rows) - len(ready),
        }
    )


def _rows(conn: Connection, access: Access, subject: str, page: Page) -> list[Any]:
    given = {"page": page, "issuer": access.issuer, "subject": subject}
    return list(conn.execute(_FIGURES, given))
