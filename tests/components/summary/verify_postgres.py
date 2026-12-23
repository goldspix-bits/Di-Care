"""Recompute a centre summary from raw tables and deny it to everyone else.

Runs after the weekly metric proof on the same disposable database.
"""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from app.identity.access import Access, Binding, FixedRoles
from app.reporting.metrics.contracts import RunRequest
from app.reporting.metrics.rules import monday
from app.reporting.metrics.service import run_week
from app.reporting.summary.service import read_summary, to_pdf
from app.sessions.lifecycle import Refused
from app.stock.counts.contracts import CountRequest
from app.stock.counts.rules import VariancePolicy
from app.stock.counts.service import read_cases, record_count
from tools.ci.services.identity import (
    COVER,
    PRIMARY,
    SECOND,
    SITE,
    SITE_ONLY,
    X,
    denied,
)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def printed(data: bytes) -> str:
    return "\n".join(
        re.sub(rb"\\([()\\])", rb"\1", line).decode("cp1252")
        for line in re.findall(rb"\((.*)\) Tj", data)
    )


def verify(admin: Engine, runtime: Engine) -> None:
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    manager = Binding(subject=str(COVER.principal_id), role="manager", scope=COVER)
    foreign = Binding(subject=str(SECOND.principal_id), role="manager", scope=SECOND)
    site_only = Binding(
        subject=str(SITE_ONLY.principal_id), role="manager", scope=SITE_ONLY
    )
    access = Access(runtime, "demo", (nurse, manager, foreign, site_only), FixedRoles())
    ask = (access, manager.subject, manager)

    def tables() -> Any:
        with admin.connect() as conn:
            return conn.exec_driver_sql("""
                SELECT (SELECT count(*) FROM observation), (SELECT count(*) FROM metric_run),
                       (SELECT count(*) FROM stock_movement), (SELECT count(*) FROM event_audit
                        WHERE decision <> 'denied')""").one()

    with admin.connect() as conn:
        today: date = conn.execute(
            text(
                "SELECT timezone(timezone, now())::date FROM site WHERE id=:s LIMIT 1"
            ),
            {"s": SITE},
        ).scalar_one()
    body = RunRequest(occurred_at=datetime.now(UTC), week_start=monday(today))
    run = run_week(*ask, UUID(int=80_001), body).result.run
    before = tables()
    first = read_summary(*ask, run.run_id)
    found = first.summary
    assert found.run == run

    # Recompute every total in SQL, without the service.
    with admin.connect() as conn:
        raw = conn.execute(
            text("""
                SELECT c.id, c.due_at < r.cutoff AS late,
                       timezone(w.timezone, s.cutoff)::date
                           BETWEEN r.week_start AND r.week_start + 6 AS fresh,
                       l.currency, abs(l.observed - l.expected) * l.unit_cost_minor AS cost
                FROM metric_run r
                JOIN site w ON w.operator_id = r.operator_id AND w.id = r.site_id
                JOIN variance_case c ON c.operator_id = r.operator_id
                     AND c.site_id = r.site_id AND c.entity_id = r.entity_id
                     AND c.created_at <= r.cutoff
                JOIN count_line l ON l.id = c.line_id
                JOIN count_snapshot s ON s.id = l.snapshot_id
                WHERE r.id = :run"""),
            {"run": run.run_id},
        ).all()
        members = conn.execute(
            text("""SELECT count(*) FILTER (WHERE counted), count(*) FROM metric_member
                    WHERE run_id = :run AND metric_code = 'verified_coverage'"""),
            {"run": run.run_id},
        ).one()
    assert raw and found.outstanding == len(raw)
    assert {c.case_id for c in found.cases} == {row.id for row in raw}
    assert found.past_due == sum(row.late for row in raw)
    assert found.opened_in_week == sum(row.fresh for row in raw)
    assert found.without_cost == sum(row.cost is None for row in raw)
    totals: dict[str, Decimal] = {}
    for row in raw:
        if row.cost is not None:
            totals[row.currency] = totals.get(row.currency, Decimal(0)) + row.cost
    assert {e.currency: Decimal(e.minor) for e in found.exposure} == totals

    # The document holds the same figures, and later facts do not change it.
    document = to_pdf(found)
    shown = printed(document)
    share = f"{members[0]} of {members[1]} ("
    for expected in (
        share, f"Open: {len(raw)}", str(run.run_id), first.digest,
        run.cutoff.astimezone(UTC).isoformat(),
    ):  # fmt: skip
        assert expected in shown, expected
    assert all(f"Case {row.id}" in shown for row in raw)
    assert tables() == before
    with admin.connect() as conn:
        lot = conn.exec_driver_sql(
            """SELECT l.lot_id, l.item_id FROM count_line l WHERE l.operator_id=%s
               AND l.entity_id=%s LIMIT 1""",
            (PRIMARY.operator_id, X),
        ).one()
    count = CountRequest.model_validate(
        dict(
            counted_at=datetime.now(UTC),
            lines=[
                dict(
                    item_id=lot.item_id, lot_id=lot.lot_id, observed="9999",
                    unit_cost=dict(minor=1, currency="INR"), reported_cause=None,
                )
            ],
        )
    )  # fmt: skip
    policy = VariancePolicy(value_threshold_minor=200_000, currency="INR")
    record_count(access, nurse.subject, nurse, UUID(int=80_002), count, policy)
    assert read_cases(*ask).open_cases == len(raw) + 1
    again = read_summary(*ask, run.run_id)
    assert again == first and to_pdf(again.summary) == document

    # No other role, entity, operator or expired grant can read it.
    with denied():
        read_summary(access, nurse.subject, nurse, run.run_id)
    for other in (foreign, site_only):
        refused(
            "not_found",
            partial(read_summary, access, other.subject, other, run.run_id),
        )
    grant = {"grant": COVER.assignment_id, "operator": COVER.operator_id}
    revoke = text("""UPDATE assignment SET revoked_at = CASE WHEN :on THEN now() END
                     WHERE id = :grant AND operator_id = :operator""")
    with admin.begin() as conn:
        assert conn.execute(revoke, {**grant, "on": True}).rowcount == 1
    try:
        with denied():
            read_summary(*ask, run.run_id)
    finally:
        with admin.begin() as conn:
            conn.execute(revoke, {**grant, "on": False})
    assert read_summary(*ask, run.run_id) == first
    print("Verified the centre summary, its totals, its document and denied access.")
