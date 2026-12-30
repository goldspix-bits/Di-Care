"""Check the shift's final database rows against totals worked out by hand.

These queries read the tables directly. They never call the application, so the
same check applies whether HTTP calls or a browser drove the shift.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

from sqlalchemy import Connection, Engine

# What each booking should leave behind. See the shift in README.md.
OUTCOMES = [
    ("SHIFT-1", "completed", "SYN-DZ-1", "barcode", "FIRST"),
    ("SHIFT-2", "shortened", "SYN-DZ-2", "barcode", "FIRST"),
    ("SHIFT-3", "completed", "SYN-OWN-3", "barcode", "BYO"),
    ("SHIFT-4", "cancelled", None, None, None),
    ("SHIFT-5", "missed", None, None, None),
    ("SHIFT-6", "completed", "SYN-DZ-4", "manual", "FIRST"),
]
# Received, then taken by uses, waste. Three first uses and one waste of ten.
STOCK = [
    ("LOT-DZ", "10", "-3", "0", "-1", "6"),
    ("LOT-SALINE", "20", "0", "-1.5", "0", "18.5"),
    ("LOT-SALINE-ALT", "5", "0", "-0.5", "0", "4.5"),
    ("LOT-TUBING", "20", "0", "-4", "0", "16"),
]
SERIALS = [
    ("SYN-DZ-1", "UNTESTED", 1),
    ("SYN-DZ-2", "UNTESTED", 1),
    ("SYN-DZ-3", "DISCARDED", 0),
    ("SYN-DZ-4", "UNTESTED", 1),
    ("SYN-DZ-5", "AVAILABLE", 0),
    ("SYN-OWN-3", "UNTESTED", 1),
]
REVIEWS = [
    ("SHIFT-1", "matched", []),
    ("SHIFT-2", "mismatch", ["invoice_amount"]),
    ("SHIFT-3", "mismatch", ["invoice_amount", "invoice_code", "invoice_ownership"]),
    ("SHIFT-4", "mismatch", ["not_delivered"]),
    ("SHIFT-6", "pending", []),
]
METRICS = [
    ("no_recorded_use", 0, 4),
    ("unverified_capture", 1, 4),
    ("verified_coverage", 3, 4),
]


def verify(admin: Engine, day: date) -> None:
    """Check the whole shift, including the count, invoices and metrics."""
    verify_care(admin, day)
    verify_office(admin)


def reader(conn: Connection) -> Callable[..., list[tuple[Any, ...]]]:
    def rows(sql: str, *params: Any) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in conn.exec_driver_sql(sql, params).all()]

    return rows


def verify_care(admin: Engine, day: date) -> None:
    """Check bookings, outcomes, serials, stock, receipts and scopes."""
    with admin.connect() as conn:
        rows = reader(conn)

        # Two imports of one file leave one booking and one session each.
        assert rows(
            """SELECT (SELECT count(*) FROM external_booking),
                      (SELECT count(*) FROM care_session),
                      (SELECT count(DISTINCT booking_id) FROM care_session)"""
        ) == [(6, 6, 6)]
        found = rows(
            """SELECT r.payload->>'source_booking_id', s.state, n.serial, u.capture,
                      (SELECT d.ownership FROM service_disposition d
                       WHERE d.session_id = s.id ORDER BY d.revision DESC LIMIT 1)
               FROM care_session s
               JOIN import_row r ON (r.operator_id, r.batch_id, r.line)
                    = (s.operator_id, s.batch_id, s.line)
               LEFT JOIN serial_use u ON u.session_id = s.id
               LEFT JOIN serial_unit n ON n.id = u.serial_id
               WHERE r.payload->>'service_date' = %s ORDER BY 1""",
            str(day),
        )
        assert found == OUTCOMES, found
        found = rows(
            """SELECT l.lot_code,
                      trim_scale(sum(m.qty_signed) FILTER (WHERE m.kind = 'receipt'))::text,
                      trim_scale(coalesce(sum(m.qty_signed) FILTER (WHERE m.kind = 'issue'), 0))::text,
                      trim_scale(coalesce(sum(m.qty_signed) FILTER (WHERE m.kind = 'use'), 0))::text,
                      trim_scale(coalesce(sum(m.qty_signed) FILTER (WHERE m.kind = 'waste'), 0))::text,
                      trim_scale(sum(m.qty_signed))::text
               FROM stock_movement m JOIN stock_lot l ON l.id = m.lot_id
               GROUP BY l.lot_code ORDER BY l.lot_code"""
        )
        assert found == STOCK, found
        # A patient's own dialyzer leaves no movement at all.
        assert rows(
            """SELECT count(*) FROM stock_movement m JOIN serial_unit s
               ON s.id = m.serial_id WHERE s.owner = 'BYO'"""
        ) == [(0,)]
        found = rows(
            """SELECT s.serial, s.state, count(u.id)::int FROM serial_unit s
               LEFT JOIN serial_use u ON u.serial_id = s.id
               GROUP BY s.serial, s.state ORDER BY s.serial"""
        )
        assert found == SERIALS, found
        # Every accepted command has one receipt, one audit row and one outbox row.
        # Refused commands leave no observation behind.
        found = rows(
            """SELECT o.event_type, r.receipts, a.audits, x.sent FROM observation o
               CROSS JOIN LATERAL (SELECT count(*) AS receipts,
                       min(c.command_key::text)::uuid AS key FROM command_receipt c
                   WHERE (c.operator_id, c.event_id) = (o.operator_id, o.event_id)) r
               CROSS JOIN LATERAL (SELECT count(*) AS audits FROM event_audit e
                   WHERE (e.operator_id, e.site_id, e.actor_id, e.command_key)
                         = (o.operator_id, o.site_id, o.actor_id, r.key)
                     AND (e.action, e.decision) = ('submit', 'accepted')) a
               CROSS JOIN LATERAL (SELECT count(*) AS sent FROM event_outbox b
                   WHERE (b.operator_id, b.event_id) = (o.operator_id, o.event_id)) x"""
        )
        assert found and all(row[1:] == (1, 1, 1) for row in found), found
        assert rows(
            """SELECT (SELECT count(*) FROM command_receipt),
                      (SELECT count(*) FROM event_outbox),
                      (SELECT count(*) FROM event_audit
                       WHERE (action, decision) = ('submit', 'accepted'))"""
        ) == [(len(found),) * 3]
        # Nothing was stored for the other operator or in another scope.
        for table in (
            "observation", "import_batch", "external_booking", "care_session",
            "session_event", "serial_use", "actual_component", "stock_movement",
            "count_snapshot", "variance_case", "invoice_fact", "comparison_case",
            "metric_run",
        ):  # fmt: skip
            scopes = rows(f"SELECT DISTINCT operator_id::text, site_id::text, entity_id::text FROM {table}")  # fmt: skip
            assert not scopes or scopes == [tuple(f"00000000-0000-0000-0000-{n:012x}" for n in (1, 3, 5))], (table, scopes)  # fmt: skip
    print("Verified the shift's care records and stock against hand-worked totals.")


def _reviews(rows: Callable[..., list[tuple[Any, ...]]]) -> list[tuple[Any, ...]]:
    return rows(
        """SELECT DISTINCT ON (1) r.payload->>'source_booking_id', c.state,
                  ARRAY(SELECT unnest(c.reasons) ORDER BY 1)
           FROM comparison_case c JOIN care_session s ON s.id = c.session_id
           JOIN import_row r ON (r.operator_id, r.batch_id, r.line)
                = (s.operator_id, s.batch_id, s.line)
           ORDER BY 1, c.revision DESC"""
    )


def verify_correction(admin: Engine, day: date) -> None:
    """After the second invoice was corrected. Billing moved nothing on the shelf."""
    verify_care(admin, day)
    with admin.connect() as conn:
        rows = reader(conn)
        found = _reviews(rows)
        assert found == [
            REVIEWS[0], ("SHIFT-2", "matched", []), *REVIEWS[2:],
        ], found  # fmt: skip
        lines = rows(
            "SELECT line_ref, revision, amount_minor FROM invoice_fact ORDER BY 1, 2"
        )
        assert lines == [
            ("INV-1", 1, 250_000), ("INV-2", 1, 260_000), ("INV-2", 2, 250_000),
            ("INV-3", 1, 250_000), ("INV-4", 1, 250_000),
        ], lines  # fmt: skip
        # Two comparisons of one day, one of them with a lost answer, and the invoices.
        assert rows(
            """SELECT c.revision, c.state FROM comparison_case c
               JOIN invoice_fact f ON f.id = c.invoice_fact
               WHERE f.line_ref = 'INV-2' ORDER BY 1"""
        ) == [(2, "mismatch"), (3, "matched")]
    print("Verified one corrected invoice, both revisions and unchanged stock.")


def verify_office(admin: Engine) -> None:
    """Check the stock count, billing reviews and weekly metrics."""
    with admin.connect() as conn:
        rows = reader(conn)
        found = rows(
            """SELECT l.lot_code, trim_scale(c.expected)::text, trim_scale(c.observed)::text,
                      v.id IS NOT NULL
               FROM count_line c JOIN stock_lot l ON l.id = c.lot_id
               LEFT JOIN variance_case v ON v.line_id = c.id ORDER BY l.lot_code"""
        )
        assert found == [
            ("LOT-DZ", "6", "2", True), ("LOT-TUBING", "16", "16", False),
        ], found  # fmt: skip
        assert rows("SELECT code FROM variance_reason") == [("value",)]
        found = _reviews(rows)
        assert found == REVIEWS, found
        found = rows(
            "SELECT metric_code, numerator, denominator FROM metric_value ORDER BY 1"
        )
        assert found == METRICS, found
    print("Verified the shift's count, reviews and metrics against hand-worked totals.")
