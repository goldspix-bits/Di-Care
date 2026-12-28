"""Store invoice observations and compare them with delivered sessions.

Nothing here issues an invoice, moves money or changes stock. Each comparison is
kept. A new one supersedes the last only when its facts or outcome differ.
"""

import base64
import binascii
import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.events.moment import before_adding
from app.finance.comparison.contracts import (
    CompareRequest,
    CompareResult,
    ImportResult,
    InvoiceImport,
    InvoiceView,
    PastComparison,
    Review,
    ReviewDetail,
    ReviewPage,
    ReviewState,
)
from app.finance.comparison.rules import Care, Delivered, Expected, Invoice, compare
from app.finance.comparison.terms import BillingTerm, find_term
from app.finance.contracts.pricing import (
    RateUnavailable,
    ServiceDisposition,
    find_price,
)
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused, require_time
from app.sessions.service import add_disposition, run_command, to_receipt

MAX_PAGE = 200
Terms = tuple[BillingTerm, ...]
_CARE: dict[str, Care] = {
    "completed": "delivered",
    "shortened": "delivered",
    "cancelled": "undelivered",
    "missed": "undelivered",
}


@dataclass(frozen=True)
class Imported:
    result: ImportResult
    created: bool


@dataclass(frozen=True)
class Compared:
    result: CompareResult
    created: bool


def _require_entity(scope: Scope) -> None:
    if scope.entity_id is None:
        raise Refused(422, "entity_required")


def _lock(conn: Connection, scope: Scope) -> None:
    """Billing writes in one entity take turns, before any session lock."""
    before_adding(conn, scope)
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"billing:{scope.operator_id}:{scope.site_id}:{scope.entity_id}"},
    )


_BOOKINGS = text("""
    SELECT b.source_booking_id, s.id FROM public.external_booking b
    JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.booking_id)
         = (b.operator_id, b.site_id, b.entity_key, b.booking_id)
    WHERE b.source = 'register' AND b.source_booking_id = ANY(:bookings)
    UNION ALL
    -- The care of these bookings is on the session of a walk-in.
    SELECT w.source_booking_id, w.id
    FROM public.walk_in_sessions(CAST(:bookings AS text[])) w
""")
_LINES = text("""
    SELECT * FROM public.invoice_fact f
    WHERE EXISTS (
        SELECT FROM unnest(CAST(:sources AS text[]), CAST(:refs AS text[])) AS w(source, line_ref)
        WHERE (w.source, w.line_ref) = (f.source, f.line_ref))
""")
_ADD_INVOICE = text("""
    INSERT INTO public.invoice_fact
        (operator_id, site_id, entity_id, source, line_ref, revision, session_id,
         service_date, code, amount_minor, currency, ownership, event_id, actor_id)
    VALUES (:operator, :site, :entity, :source, :line_ref, :revision, :session,
            :service_date, :code, :amount_minor, :currency, :ownership, :event, :actor)
""")


def import_invoices(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: InvoiceImport,
    terms: Terms,
) -> Imported:
    """Accept all lines or none, then compare every session they name."""
    access.read(subject, binding, "finance.invoice.import")
    scope = binding.scope
    _require_entity(scope)

    def write(conn: Connection) -> None:
        _lock(conn, scope)
        _check_time(conn, request.occurred_at)
        found = {
            row.source_booking_id: row.id
            for row in conn.execute(
                _BOOKINGS, {"bookings": [x.source_booking_id for x in request.lines]}
            )
        }
        earlier: dict[tuple[str, str], list[Any]] = {}
        for row in conn.execute(
            _LINES,
            {
                "sources": [x.source for x in request.lines],
                "refs": [x.line_ref for x in request.lines],
            },
        ):
            earlier.setdefault((row.source, row.line_ref), []).append(row)
        owners = {name: rows[0].session_id for name, rows in earlier.items()}
        fresh = []
        for index, line in enumerate(request.lines):
            field = (f"lines.{index}",)
            session = found.get(line.source_booking_id)
            if session is None:
                raise Refused(422, "unknown_booking", field)
            name = (line.source, line.line_ref)
            if owners.setdefault(name, session) != session:
                raise Refused(409, "invoice_moved", field)
            values = line.model_dump(exclude={"source_booking_id"})
            same = [r for r in earlier.get(name, []) if r.revision == line.revision]
            if not same:
                fresh.append({**values, "session": session})
            elif any(getattr(same[0], k) != v for k, v in values.items()):
                raise Refused(409, "revision_conflict", field)
        if fresh:
            base = _base(scope, key)
            conn.execute(_ADD_INVOICE, [{**base, **values} for values in fresh])
        _compare(conn, scope, key, set(found.values()), terms)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "billing.invoices_observed",
        request.occurred_at,
        {"lines": request.model_dump(mode="json")["lines"]},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        added = conn.scalar(
            text("SELECT count(*) FROM public.invoice_fact WHERE event_id = :event"),
            {"event": key},
        )
        sessions = [
            row.id
            for row in conn.execute(
                _BOOKINGS, {"bookings": [x.source_booking_id for x in request.lines]}
            )
        ]
        reviews = _reviews(conn, "c.session_id = ANY(:sessions)", sessions=sessions)
    return Imported(
        ImportResult(
            receipt=to_receipt(receipt),
            added=added or 0,
            unchanged=len(request.lines) - (added or 0),
            reviews=tuple(reviews),
        ),
        created,
    )


def compare_day(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: CompareRequest,
    terms: Terms,
) -> Compared:
    access.read(subject, binding, "finance.compare")
    scope = binding.scope
    _require_entity(scope)
    sessions = text("""
        SELECT s.id FROM public.care_session s
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
             = (s.operator_id, s.batch_id, s.line)
        WHERE r.payload->>'service_date' = :day
    """)
    day = {"day": request.service_date.isoformat()}

    def write(conn: Connection) -> None:
        _lock(conn, scope)
        _check_time(conn, request.occurred_at)
        _compare(conn, scope, key, set(conn.scalars(sessions, day)), terms)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "billing.day_compared",
        request.occurred_at,
        {"service_date": day["day"]},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        total: int = conn.execute(
            text(f"SELECT count(*) FROM ({_REVIEW}) c WHERE c.booked_date = :day"),
            {"day": request.service_date},
        ).scalar_one()
    return Compared(
        CompareResult(
            receipt=to_receipt(receipt),
            service_date=request.service_date,
            sessions=total,
        ),
        created,
    )


def _check_time(conn: Connection, at: Any) -> None:
    require_time(at, conn.execute(text("SELECT clock_timestamp()")).scalar_one(), None)


def _base(scope: Scope, event: UUID) -> dict[str, object]:
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        event=event,
    )


_FACTS = text("""
    SELECT s.id, s.state, r.payload AS booking, d.ownership, d.rate_revision AS disposed_rate,
           (SELECT timezone(w.timezone, b.observed_at)::date FROM public.session_event b
            WHERE b.session_id = s.id AND b.kind = 'started') AS delivered_on,
           (SELECT count(*) > 1 FROM public.serial_use u
            WHERE u.session_id = s.id) AS replaced
    FROM public.care_session s
    JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    LEFT JOIN LATERAL (
        SELECT x.ownership, x.rate_revision FROM public.service_disposition x
        WHERE (x.operator_id, x.site_id, x.entity_key, x.session_id)
              = (s.operator_id, s.site_id, s.entity_key, s.id)
        ORDER BY x.revision DESC LIMIT 1
    ) d ON true
    WHERE s.id = ANY(:sessions) ORDER BY s.id
""")
_CURRENT_INVOICES = text("""
    SELECT DISTINCT ON (session_id, source, line_ref) *
    FROM public.invoice_fact WHERE session_id = ANY(:sessions)
    ORDER BY session_id, source, line_ref, revision DESC
""")
_LATEST = text("""
    SELECT DISTINCT ON (session_id) * FROM public.comparison_case
    WHERE session_id = ANY(:sessions) ORDER BY session_id, revision DESC
""")
_ADD_CASE = text("""
    INSERT INTO public.comparison_case
        (operator_id, site_id, entity_id, session_id, revision, supersedes, invoice_fact,
         delivered_on, ownership, expected_code, rate_revision, due_on, state, reasons,
         notes, event_id, actor_id)
    VALUES (:operator, :site, :entity, :session, :revision, :supersedes, :invoice_fact,
            :delivered_on, :ownership, :expected_code, :rate_revision, :due_on, :state,
            :reasons, :notes, :event, :actor)
""")


def _compare(
    conn: Connection,
    scope: Scope,
    event: UUID,
    sessions: Collection[UUID],
    terms: Terms,
) -> None:
    ids = {"sessions": list(sessions)}
    # Lock first. The facts are read afterwards, so a finish or late scan that
    # committed meanwhile is included.
    conn.execute(
        text("""SELECT id FROM public.care_session WHERE id = ANY(:sessions)
            ORDER BY id FOR UPDATE"""),
        ids,
    ).all()
    invoices: dict[UUID, list[Any]] = {}
    for row in conn.execute(_CURRENT_INVOICES, ids):
        invoices.setdefault(row.session_id, []).append(row)
    latest = {row.session_id: row for row in conn.execute(_LATEST, ids)}
    for row in conn.execute(_FACTS, ids).all():
        lines = invoices.get(row.id, [])
        care = _CARE.get(row.state, "open")
        if care != "delivered" and not lines:
            continue
        _compare_one(conn, scope, event, row, care, lines, latest.get(row.id), terms)


def _compare_one(
    conn: Connection,
    scope: Scope,
    event: UUID,
    row: Any,
    care: Care,
    lines: list[Any],
    last: Any,
    terms: Terms,
) -> None:
    delivered = care == "delivered"
    term = (
        find_term(
            terms,
            row.booking["booked_service"],
            row.booking["payer_code"],
            row.ownership,
        )
        if delivered
        else None
    )
    price = None
    if term is not None:
        try:
            price = find_price(conn, scope, term.rate_key, row.delivered_on)
        except RateUnavailable:
            pass
    if price is not None and price.disposition.value != row.ownership:
        # The approved rate is for another kind of service. Do not guess.
        price = None
    outcome = compare(
        Delivered(
            care,
            row.delivered_on if delivered else None,
            row.ownership,
            row.replaced,
        ),
        date.fromisoformat(row.booking["service_date"]),
        None
        if term is None
        else Expected(
            term.service,
            term.invoice_due_days,
            price.amount_minor if price else None,
            price.currency if price else None,
        ),
        [
            Invoice(x.service_date, x.code, x.amount_minor, x.currency, x.ownership)
            for x in lines
        ],
    )
    found = dict(
        invoice_fact=lines[0].id if len(lines) == 1 else None,
        delivered_on=row.delivered_on if delivered else None,
        ownership=row.ownership,
        expected_code=term.service if term else None,
        rate_revision=price.rate_revision if price else None,
        due_on=outcome.due_on,
        state=outcome.state,
        reasons=list(outcome.reasons),
        notes=list(outcome.notes),
    )
    # The session shows the rate that its comparison used, also after a correction.
    if price is not None and row.disposed_rate != price.rate_revision:
        add_disposition(
            conn,
            scope,
            row.id,
            ServiceDisposition(row.ownership),
            price.rate_revision,
        )
    if last is not None and all(getattr(last, k) == v for k, v in found.items()):
        return
    conn.execute(
        _ADD_CASE,
        dict(
            **_base(scope, event),
            **found,
            session=row.id,
            revision=last.revision + 1 if last else 1,
            supersedes=last.id if last else None,
        ),
    )


def _review_sql(
    moment: str,
    kept: str = "",
    zone: str = "w.timezone",
    day: str = "c.delivered_on",
    several: str = "false",
) -> str:
    """The latest comparison of each session, with overdue worked out for a moment."""
    return f"""
    SELECT DISTINCT ON (c.session_id) c.*, {day} AS care_day,
           r.payload->>'source_booking_id' AS source_booking_id,
           r.payload->>'booked_service' AS booked_service,
           r.payload->>'payer_code' AS payer_code,
           (r.payload->>'service_date')::date AS booked_date,
           CASE WHEN c.state = 'pending'
                     AND timezone({zone}, {moment})::date > c.due_on
                THEN 'overdue' ELSE c.state END AS shown,
           p.amount_minor AS expected_amount_minor, p.currency AS expected_currency,
           to_jsonb(f) AS invoice, {several} AS several
    FROM public.comparison_case c
    JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
         = (c.operator_id, c.site_id, c.entity_key, c.session_id)
    JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
         = (s.operator_id, s.batch_id, s.line)
    LEFT JOIN public.service_rate p
      ON (p.operator_id, p.rate_revision) = (c.operator_id, c.rate_revision)
    LEFT JOIN public.invoice_fact f ON (f.operator_id, f.site_id, f.entity_key, f.id)
         = (c.operator_id, c.site_id, c.entity_key, c.invoice_fact)
    {kept}
    ORDER BY c.session_id, c.revision DESC
"""


# An earlier comparison did not always say so. The figures of a past day stay as they were.
_REVIEW = _review_sql(
    "statement_timestamp()",
    several="""c.invoice_fact IS NULL AND 1 < (
           SELECT count(DISTINCT (n.source, n.line_ref)) FROM public.invoice_fact n
           WHERE (n.operator_id, n.site_id, n.entity_key, n.session_id)
                 = (c.operator_id, c.site_id, c.entity_key, c.session_id))""",
)
_REVIEW_THEN = _review_sql(
    "CAST(:cutoff AS timestamptz)",
    "WHERE c.created_at <= :cutoff",
    "coalesce(CAST(:zone AS text), w.timezone)",
    # The same day as in the figures, also if the time zone was corrected since.
    """CASE WHEN c.delivered_on IS NOT NULL THEN coalesce((
           SELECT timezone(CAST(:zone AS text), e.observed_at)::date
           FROM public.session_event e
           WHERE (e.operator_id, e.site_id, e.entity_key, e.session_id)
                 = (c.operator_id, c.site_id, c.entity_key, c.session_id)
             AND e.kind = 'started'), c.delivered_on) END""",
)


def reviews_at(
    conn: Connection, cutoff: datetime, zone: str | None = None
) -> list[Review]:
    """Every review as it stood then, on the caller's scoped transaction.

    `zone` is the time zone that the site had then. Without it, the one of now counts.
    The caller authorizes. This gives no access to the billing routes.
    """
    rows = conn.execute(
        text(f"SELECT * FROM ({_REVIEW_THEN}) c ORDER BY c.booked_date, c.session_id"),
        {"cutoff": cutoff, "zone": zone},
    )
    return [_review(row) for row in rows]


def _reviews(conn: Connection, where: str, **params: object) -> list[Review]:
    rows = conn.execute(
        text(
            f"""SELECT * FROM ({_REVIEW}) c WHERE {where}
                ORDER BY c.booked_date, c.session_id"""
        ),
        params,
    )
    return [_review(row) for row in rows]


def _review(row: Any) -> Review:
    unnamed = row.several and "multiple_invoices" not in row.reasons
    return Review(
        session_id=row.session_id,
        source_booking_id=row.source_booking_id,
        booked_service=row.booked_service,
        payer_code=row.payer_code,
        booked_date=row.booked_date,
        delivered_on=row.care_day,
        ownership=row.ownership,
        revision=row.revision,
        state=row.shown,
        reasons=(*row.reasons, *(("multiple_invoices",) if unnamed else ())),
        notes=tuple(note for note in row.notes if note == "booking_date"),
        dialyzer_replaced="dialyzer_replaced" in row.notes,
        due_on=row.due_on,
        expected_code=row.expected_code,
        expected_amount_minor=row.expected_amount_minor,
        expected_currency=row.expected_currency,
        rate_revision=row.rate_revision,
        invoice=None if row.invoice is None else _invoice(row.invoice),
        compared_at=row.created_at,
    )


def _invoice(row: Any) -> InvoiceView:
    fields = InvoiceView.model_fields.keys() - {"received_at"}
    return InvoiceView(**{k: row[k] for k in fields}, received_at=row["created_at"])


def read_review(
    access: Access, subject: str, binding: Binding, session_id: UUID
) -> ReviewDetail:
    access.read(subject, binding, "finance.review.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        # One statement, so the review, invoices and history agree.
        row = conn.execute(
            text(f"""
                SELECT c.*,
                       (SELECT coalesce(json_agg(f ORDER BY f.source, f.line_ref, f.revision), '[]')
                        FROM public.invoice_fact f WHERE f.session_id = c.session_id) AS invoices,
                       (SELECT json_agg(h ORDER BY h.revision) FROM public.comparison_case h
                        WHERE h.session_id = c.session_id) AS history
                FROM ({_REVIEW}) c WHERE c.session_id = :session"""),
            {"session": session_id},
        ).one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    return ReviewDetail(
        review=_review(row),
        invoices=tuple(_invoice(invoice) for invoice in row.invoices),
        history=tuple(
            PastComparison(
                revision=past["revision"],
                state=past["state"],
                reasons=tuple(past["reasons"]),
                compared_at=past["created_at"],
            )
            for past in row.history
        ),
    )


def _encode_cursor(day: date, session_id: UUID) -> str:
    raw = json.dumps([day.isoformat(), str(session_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[date, UUID]:
    try:
        day, session = json.loads(
            base64.b64decode(cursor, altchars=b"-_", validate=True)
        )
        return date.fromisoformat(day), UUID(session)
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise Refused(422, "invalid_cursor", ("cursor",)) from exc


def read_reviews(
    access: Access,
    subject: str,
    binding: Binding,
    state: ReviewState | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> ReviewPage:
    """Without a state, return everything that still needs attention."""
    access.read(subject, binding, "finance.review.read")
    if not 0 < limit <= MAX_PAGE:
        raise Refused(422, "invalid_limit", ("limit",))
    params: dict[str, object] = {"limit": limit + 1}
    where = "c.shown <> 'matched'"
    if state is not None:
        where, params["state"] = "c.shown = :state", state
    if cursor is not None:
        day, session = _decode_cursor(cursor)
        where += " AND (c.booked_date, c.session_id) > (:day, CAST(:session AS uuid))"
        params.update(day=day, session=session)
    with scoped_transaction(access.engine, binding.scope) as conn:
        # One statement, so the counts and the page agree. An empty page still
        # returns one row, which holds the counts alone.
        found = conn.execute(
            text(f"""
                WITH every AS MATERIALIZED ({_REVIEW}), page AS (
                    SELECT * FROM every c WHERE {where}
                    ORDER BY c.booked_date, c.session_id LIMIT :limit
                )
                SELECT (SELECT coalesce(json_object_agg(shown, sessions), '{{}}')
                        FROM (SELECT shown, count(*) AS sessions FROM every GROUP BY 1) t
                       ) AS totals, page.*
                FROM (SELECT) AS one LEFT JOIN page ON true
                ORDER BY page.booked_date, page.session_id"""),
            params,
        ).all()
    totals = found[0].totals
    rows = [_review(row) for row in found if row.session_id is not None]
    page = rows[:limit]
    states: tuple[ReviewState, ...] = (
        "pending",
        "overdue",
        "matched",
        "mismatch",
        "unavailable",
    )
    return ReviewPage(
        counts={name: totals.get(name, 0) for name in states},
        reviews=tuple(page),
        next_cursor=_encode_cursor(page[-1].booked_date, page[-1].session_id)
        if len(rows) > limit
        else None,
    )
