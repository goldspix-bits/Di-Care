"""Recompute a centre summary from raw tables and deny it to everyone else.

Runs after the weekly metric proof on the same disposable database.
"""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from app.finance.comparison.contracts import CompareRequest, InvoiceImport
from app.finance.comparison.service import (
    compare_day,
    import_invoices,
    read_reviews,
    reviews_at,
)
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import scoped_transaction
from app.reporting.metrics.contracts import MetricRun, RunRequest
from app.reporting.metrics.rules import monday
from app.reporting.metrics.service import run_week
from app.reporting.summary.contracts import Summary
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


def billing_matches(
    admin: Engine, runtime: Engine, run: MetricRun, found: Summary
) -> None:
    """Work the billing part out again from the raw rows, one session at a time."""
    with admin.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT c.session_id, c.revision, c.state, c.due_on, c.delivered_on,
                       (r.payload->>'service_date')::date AS booked, c.created_at,
                       r.payload->>'source_booking_id' AS booking, f.amount_minor AS billed,
                       timezone(w.timezone, CAST(:cutoff AS timestamptz))::date AS today
                FROM comparison_case c
                JOIN care_session s ON s.id = c.session_id
                JOIN site w ON w.operator_id = c.operator_id AND w.id = c.site_id
                JOIN import_row r ON r.operator_id = s.operator_id
                     AND r.batch_id = s.batch_id AND r.line = s.line
                LEFT JOIN invoice_fact f ON f.id = c.invoice_fact
                WHERE c.operator_id = :operator AND c.entity_id = :entity"""),
            {
                "cutoff": run.cutoff,
                "operator": PRIMARY.operator_id,
                "entity": X,
            },
        ).all()
        delivered = set(
            conn.scalars(
                text("SELECT session_id FROM metric_member WHERE run_id = :run"),
                {"run": run.run_id},
            )
        )
    latest: dict[UUID, Any] = {}
    for row in sorted(rows, key=lambda row: row.revision):
        if row.created_at <= run.cutoff:
            latest[row.session_id] = row
    states = {
        key: "overdue"
        if row.state == "pending" and row.today > row.due_on
        else row.state
        for key, row in latest.items()
    }
    week = dict.fromkeys(
        ("matched", "pending", "overdue", "mismatch", "unavailable"), 0
    )
    for key, row in latest.items():
        if run.week_start <= (row.delivered_on or row.booked) <= run.week_end:
            week[states[key]] += 1
    billing = found.billing
    assert latest and billing.week.model_dump() == week, (billing.week, week)
    assert billing.not_compared == len(delivered - latest.keys())
    expected = {
        (row.booking, states[key], row.billed)
        for key, row in latest.items()
        if states[key] not in ("matched", "pending")
    }
    actual = {
        (i.source_booking_id, i.state, i.invoiced_amount_minor) for i in billing.items
    }
    assert expected and actual == expected, (actual, expected)
    assert billing.outstanding == len(expected)
    assert billing.last_compared == max(row.created_at for row in latest.values())
    # Before the first comparison nothing is known. Much later a missing invoice
    # is overdue, although no row changed.
    with scoped_transaction(runtime, PRIMARY) as conn:
        first = min(row.created_at for row in rows)
        assert reviews_at(conn, first - timedelta(microseconds=1)) == []
        later = reviews_at(conn, run.cutoff + timedelta(days=400))
        assert any(row.state == "pending" for row in latest.values())
        assert {r.state for r in later}.isdisjoint({"pending"})


def bill_after_the_cutoff(
    admin: Engine, access: Access, biller: Binding, run_id: UUID
) -> None:
    """Correct one invoice and compare one more day, as billing staff would."""
    with admin.connect() as conn:
        line = conn.execute(
            text("""
                SELECT f.source, f.line_ref, f.revision + 1 AS revision, f.service_date,
                       f.code, f.currency, f.ownership, b.source_booking_id
                FROM invoice_fact f JOIN care_session s ON s.id = f.session_id
                JOIN external_booking b ON b.booking_id = s.booking_id
                WHERE f.operator_id = :operator AND f.entity_id = :entity
                ORDER BY f.revision DESC, f.id LIMIT 1"""),
            {"operator": PRIMARY.operator_id, "entity": X},
        ).one()
    alone = Access(access.engine, "demo", (biller,), FixedRoles())
    changed = InvoiceImport.model_validate(
        dict(
            occurred_at=datetime.now(UTC),
            lines=[{**line._mapping, "amount_minor": 777}],
        )
    )
    saved = import_invoices(
        alone, biller.subject, biller, UUID(int=80_003), changed, ()
    ).result
    assert saved.added == 1 and saved.reviews[0].compared_at > changed.occurred_at
    # Also compare a delivered session of the week that had no comparison yet.
    with admin.connect() as conn:
        day: date = conn.execute(
            text("""
                SELECT (r.payload->>'service_date')::date FROM metric_member m
                JOIN care_session s ON s.id = m.session_id
                JOIN import_row r ON r.operator_id = s.operator_id
                     AND r.batch_id = s.batch_id AND r.line = s.line
                WHERE m.run_id = :run AND NOT EXISTS (
                    SELECT FROM comparison_case c WHERE c.session_id = m.session_id)
                LIMIT 1"""),
            {"run": run_id},
        ).scalar_one()
    request = CompareRequest(occurred_at=datetime.now(UTC), service_date=day)
    compare_day(alone, biller.subject, biller, UUID(int=80_004), request, ())


def verify(admin: Engine, runtime: Engine) -> None:
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)
    manager = Binding(subject=str(COVER.principal_id), role="manager", scope=COVER)
    foreign = Binding(subject=str(SECOND.principal_id), role="manager", scope=SECOND)
    site_only = Binding(
        subject=str(SITE_ONLY.principal_id), role="manager", scope=SITE_ONLY
    )
    biller = Binding(subject=str(PRIMARY.principal_id), role="billing", scope=PRIMARY)
    access = Access(runtime, "demo", (nurse, manager, foreign, site_only), FixedRoles())
    # The summary is the only way in. The billing pages stay closed to managers.
    with denied():
        read_reviews(access, manager.subject, manager)
    ask = (access, manager.subject, manager)
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "GRANT SELECT ON public.adjustment, public.adjustment_decision TO scope_reader"
        )

    def tables() -> Any:
        with admin.connect() as conn:
            return conn.exec_driver_sql("""
                SELECT (SELECT count(*) FROM observation), (SELECT count(*) FROM metric_run),
                       (SELECT count(*) FROM stock_movement), (SELECT count(*) FROM event_audit
                        WHERE decision <> 'denied')""").one()

    with admin.connect() as conn:
        today: date = conn.execute(
            text(
                "SELECT timezone(timezone, now())::date FROM site"
                " WHERE operator_id=:o AND id=:s"
            ),
            {"o": PRIMARY.operator_id, "s": SITE},
        ).scalar_one()
    body = RunRequest(occurred_at=datetime.now(UTC), week_start=monday(today))
    run = run_week(*ask, UUID(int=80_001), body).result.run
    before = tables()
    first = read_summary(*ask, run.run_id)
    found = first.summary
    assert found.run == run
    billing_matches(admin, runtime, run, found)

    # Recompute every total in SQL, without the service.
    with admin.connect() as conn:
        raw = conn.execute(
            text("""
                SELECT c.id, l.lot_id, c.due_at < r.cutoff AS late,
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
                WHERE r.id = :run
                  -- Only the last count of a lot is open work.
                  AND l.id = (
                    SELECT n.id FROM count_line n
                    JOIN count_snapshot t ON t.id = n.snapshot_id
                    WHERE n.operator_id = l.operator_id AND n.site_id = l.site_id
                      AND n.entity_id = l.entity_id AND n.lot_id = l.lot_id
                      AND n.created_at <= r.cutoff
                    ORDER BY t.cutoff DESC, n.created_at DESC, n.id DESC LIMIT 1)"""),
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
    # The new count takes the place of an open case about the same lot.
    replaced = sum(row.lot_id == lot.lot_id for row in raw)
    assert read_cases(*ask).open_cases == len(raw) + 1 - replaced
    bill_after_the_cutoff(admin, access, biller, run.run_id)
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
