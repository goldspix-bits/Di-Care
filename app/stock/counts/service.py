"""Record a physical count against a frozen set of movements.

The snapshot, its members, lines, cases, receipt, audit and outbox entry commit
together. A later movement never changes an earlier count.
"""

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.events.moment import before_adding
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused, require_time
from app.sessions.service import run_command, to_receipt
from app.stock.counts.contracts import (
    CasePage,
    CountLine,
    CountRequest,
    CountResult,
    CountView,
    VarianceCase,
)
from app.stock.counts.rules import (
    REPEAT_DAYS,
    Prior,
    Variance,
    VariancePolicy,
    assess,
)

MAX_PAGE = 200
DEFAULT_REVIEW_DAYS = 7


@dataclass(frozen=True)
class Counted:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: CountResult
    created: bool


# A movement counts from when it happened. A receipt has no separate event time.
# A clock can run ahead. What is recorded has happened.
_HAPPENED = "least(o.occurred_at, m.created_at)"
_MOVEMENTS = text(f"""
    SELECT m.id, m.lot_id, m.qty_signed
    FROM public.stock_movement m
    LEFT JOIN public.observation o
      ON (o.operator_id, o.event_id) = (m.operator_id, m.event_id)
    WHERE m.lot_id = ANY(:lots) AND {_HAPPENED} <= :cutoff
    ORDER BY m.id
""")
_ADD_SNAPSHOT = text("""
    INSERT INTO public.count_snapshot
        (operator_id, site_id, entity_id, id, event_id, cutoff, business_date,
         source_version, value_threshold_minor, currency, actor_id)
    VALUES (:operator, :site, :entity, :count, :count, :cutoff, :day,
            :source, :threshold, :currency, :actor)
""")
_ADD_MEMBERS = text("""
    INSERT INTO public.snapshot_movement
        (operator_id, site_id, entity_id, snapshot_id, movement_id, actor_id)
    SELECT :operator, :site, CAST(:entity AS uuid), :count, id, :actor
    FROM unnest(CAST(:members AS uuid[])) AS id
""")
_ADD_LINE = text("""
    INSERT INTO public.count_line
        (operator_id, site_id, entity_id, snapshot_id, line, item_id, lot_id, expected,
         observed, unit_cost_minor, currency, reported_cause, actor_id)
    VALUES (:operator, :site, :entity, :count, :line, :item, :lot, :expected,
            :observed, :cost, :currency, :cause, :actor)
    RETURNING id
""")
_ADD_CASE = text("""
    INSERT INTO public.variance_case
        (operator_id, site_id, entity_id, line_id, item_id, business_date, delta,
         owner, due_at, actor_id)
    VALUES (:operator, :site, :entity, :line, :item, :day, :delta, :actor, :due, :actor)
    RETURNING id
""")
_ADD_REASON = text("""
    INSERT INTO public.variance_reason
        (operator_id, site_id, entity_id, case_id, code, actor_id)
    VALUES (:operator, :site, :entity, :case, :code, :actor)
""")


def record_count(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    request: CountRequest,
    policy: VariancePolicy | None,
) -> Counted:
    access.read(subject, binding, "stock.count")

    def write(conn: Connection) -> None:
        _write_count(conn, binding.scope, key, request, policy)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "stock.counted",
        request.counted_at,
        {"lines": request.model_dump(mode="json")["lines"]},
        write,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        count = _load(conn, key)
    return Counted(CountResult(receipt=to_receipt(receipt), count=count), created)


def _write_count(
    conn: Connection,
    scope: Scope,
    key: UUID,
    request: CountRequest,
    policy: VariancePolicy | None,
) -> None:
    before_adding(conn, scope)
    # Counts in one scope take turns, so each sees the cases of those before it.
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"count:{scope.operator_id}:{scope.site_id}:{scope.entity_id}"},
    )
    recorded = conn.execute(
        text("""SELECT clock_timestamp() AS now, received_at, business_date AS day
            FROM public.observation WHERE event_id = :event"""),
        {"event": key},
    ).one()
    day: date = recorded.day
    require_time(request.counted_at, recorded.now, None, "counted_at")
    # A clock can run ahead. Without this, the next count would look older than this one.
    cutoff = min(request.counted_at, recorded.received_at)
    lots = [line.lot_id for line in request.lines]
    known = {
        (row.id, row.item_id)
        for row in conn.execute(
            text("SELECT id, item_id FROM public.stock_lot WHERE id = ANY(:lots)"),
            {"lots": lots},
        )
    }
    for index, line in enumerate(request.lines):
        if (line.lot_id, line.item_id) not in known:
            raise Refused(422, "unknown_lot", (f"lines.{index}",))
        if policy and line.unit_cost and line.unit_cost.currency != policy.currency:
            raise Refused(422, "currency_mismatch", (f"lines.{index}.unit_cost",))
    # A correction of these lots is either known here, or sees this count.
    for lot in sorted(lots):
        conn.execute(
            text("SELECT public.lock_stock_lot(:operator, :site, :entity, :lot)"),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=str(scope.entity_id or "site"),
                lot=lot,
            ),
        )
    # One statement decides membership. Everything below uses its rows.
    members = conn.execute(_MOVEMENTS, {"lots": lots, "cutoff": cutoff}).all()
    expected = dict.fromkeys(lots, Decimal(0))
    for row in members:
        expected[row.lot_id] += row.qty_signed
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        count=key,
        day=day,
    )
    conn.execute(
        _ADD_SNAPSHOT,
        dict(
            **base,
            cutoff=cutoff,
            source=sha256(
                "\n".join(str(row.id) for row in members).encode()
            ).hexdigest(),
            threshold=policy.value_threshold_minor if policy else None,
            currency=policy.currency if policy else None,
        ),
    )
    conn.execute(_ADD_MEMBERS, dict(**base, members=[row.id for row in members]))
    history: dict[UUID, list[Prior]] = {}
    for row in conn.execute(
        # What was counted later on the same day is no history of this count.
        text("""SELECT v.item_id, v.business_date, v.confirmed_cause
            FROM public.variance_case v
            JOIN public.count_line l ON (l.operator_id, l.site_id, l.entity_key, l.id)
                 = (v.operator_id, v.site_id, v.entity_key, v.line_id)
            JOIN public.count_snapshot s ON (s.operator_id, s.site_id, s.entity_key, s.id)
                 = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id)
            WHERE v.item_id = ANY(:items) AND v.business_date BETWEEN :first AND :day
              AND s.cutoff <= :cutoff"""),
        {
            "cutoff": cutoff,
            "items": [line.item_id for line in request.lines],
            "first": day - timedelta(days=REPEAT_DAYS),
            "day": day,
        },
    ):
        prior = Prior(row.business_date, row.confirmed_cause)
        history.setdefault(row.item_id, []).append(prior)
    due = request.counted_at + timedelta(
        days=policy.review_days if policy else DEFAULT_REVIEW_DAYS
    )
    for number, line in enumerate(request.lines, 1):
        cost = line.unit_cost
        variance = Variance(
            expected[line.lot_id],
            Decimal(line.observed),
            cost.minor if cost else None,
            line.reported_cause,
            day,
        )
        line_id = conn.scalar(
            _ADD_LINE,
            dict(
                **base,
                line=number,
                item=line.item_id,
                lot=line.lot_id,
                expected=variance.expected,
                observed=variance.observed,
                cost=variance.unit_cost_minor,
                currency=cost.currency if cost else None,
                cause=line.reported_cause,
            ),
        )
        reasons = assess(variance, history.get(line.item_id, []), policy)
        if reasons:
            case = conn.scalar(
                _ADD_CASE,
                dict(
                    **base,
                    line=line_id,
                    item=line.item_id,
                    delta=variance.delta,
                    due=due,
                ),
            )
            conn.execute(
                _ADD_REASON, [dict(**base, case=case, code=code) for code in reasons]
            )


def _plain(value: Decimal) -> str:
    """Every digit and no exponent. `normalize` would round long products."""
    number = format(value, "f")
    return number.rstrip("0").rstrip(".") if "." in number else number


def _exposure(delta: Decimal, cost: int | None) -> str | None:
    found = Variance(Decimal(0), delta, cost, None, datetime.min.date()).exposure_minor
    return None if found is None else _plain(found)


def _load(conn: Connection, count_id: UUID) -> CountView:
    head = conn.execute(
        text("SELECT * FROM public.count_snapshot WHERE id = :count"),
        {"count": count_id},
    ).one_or_none()
    if head is None:
        raise Refused(404, "not_found")
    rows = conn.execute(
        text(f"""
            SELECT l.id, l.item_id, i.code AS item_code, l.lot_id, t.lot_code, i.base_unit,
                   l.expected, l.observed, l.unit_cost_minor, l.currency, l.reported_cause,
                   c.id AS case_id, h.members, h.late
            FROM public.count_line l
            JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
                 = (l.operator_id, l.site_id, l.entity_key, l.item_id)
            JOIN public.stock_lot t ON (t.operator_id, t.site_id, t.entity_key, t.id)
                 = (l.operator_id, l.site_id, l.entity_key, l.lot_id)
            LEFT JOIN public.variance_case c
              ON (c.operator_id, c.site_id, c.entity_key, c.line_id)
                 = (l.operator_id, l.site_id, l.entity_key, l.id)
            CROSS JOIN LATERAL (
                SELECT count(s.movement_id) AS members,
                       count(*) FILTER (WHERE s.movement_id IS NULL
                                        AND {_HAPPENED} <= :cutoff) AS late
                FROM public.stock_movement m
                LEFT JOIN public.observation o
                  ON (o.operator_id, o.event_id) = (m.operator_id, m.event_id)
                LEFT JOIN public.snapshot_movement s
                  ON (s.operator_id, s.site_id, s.entity_key, s.movement_id)
                     = (m.operator_id, m.site_id, m.entity_key, m.id)
                     AND s.snapshot_id = l.snapshot_id
                WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
                      = (l.operator_id, l.site_id, l.entity_key, l.lot_id)
            ) h
            WHERE l.snapshot_id = :count ORDER BY l.line"""),
        {"count": count_id, "cutoff": head.cutoff},
    )
    return CountView(
        count_id=head.id,
        counted_at=head.cutoff,
        business_date=head.business_date,
        recorded_at=head.created_at,
        source_version=head.source_version,
        value_threshold_minor=head.value_threshold_minor,
        lines=tuple(
            CountLine(
                line_id=row.id,
                item_id=row.item_id,
                item_code=row.item_code,
                lot_id=row.lot_id,
                lot_code=row.lot_code,
                base_unit=row.base_unit,
                expected=_plain(row.expected),
                observed=_plain(row.observed),
                delta=_plain(row.observed - row.expected),
                unit_cost_minor=row.unit_cost_minor,
                currency=row.currency,
                exposure_minor=_exposure(
                    row.observed - row.expected, row.unit_cost_minor
                ),
                reported_cause=row.reported_cause,
                movements=row.members,
                late_movements=row.late,
                case_id=row.case_id,
            )
            for row in rows
        ),
    )


def read_count(
    access: Access, subject: str, binding: Binding, count_id: UUID
) -> CountView:
    access.read(subject, binding, "variance.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return _load(conn, count_id)


def _encode_cursor(due_at: datetime, case_id: UUID) -> str:
    raw = json.dumps([due_at.isoformat(), str(case_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        due, case = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        at = datetime.fromisoformat(due)
        if at.utcoffset() is None:
            raise ValueError
        return at, UUID(case)
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise Refused(422, "invalid_cursor", ("cursor",)) from exc


# The page is chosen first, and each detail is looked up by its key. As one join of
# many tables, this took minutes when the database expected a single row.
_DETAILS = """
    SELECT c.*, l.snapshot_id, l.lot_id, t.lot_code, i.code AS item_code,
           i.base_unit, l.unit_cost_minor, l.currency, s.cutoff,
           ARRAY(SELECT r.code FROM public.variance_reason r
                 WHERE (r.operator_id, r.site_id, r.entity_key, r.case_id)
                       = (c.operator_id, c.site_id, c.entity_key, c.id)
                 ORDER BY r.code COLLATE "C") AS reasons
    FROM chosen c
    CROSS JOIN LATERAL (SELECT * FROM public.count_line l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (c.operator_id, c.site_id, c.entity_key, c.line_id) LIMIT 1) l
    CROSS JOIN LATERAL (SELECT * FROM public.count_snapshot s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id) LIMIT 1) s
    CROSS JOIN LATERAL (SELECT * FROM public.stock_item i
        WHERE (i.operator_id, i.site_id, i.entity_key, i.id)
              = (l.operator_id, l.site_id, l.entity_key, l.item_id) LIMIT 1) i
    CROSS JOIN LATERAL (SELECT * FROM public.stock_lot t
        WHERE (t.operator_id, t.site_id, t.entity_key, t.id)
              = (l.operator_id, l.site_id, l.entity_key, l.lot_id) LIMIT 1) t
"""


def _case(row: Any) -> VarianceCase:
    return VarianceCase(
        case_id=row.id,
        count_id=row.snapshot_id,
        line_id=row.line_id,
        item_id=row.item_id,
        item_code=row.item_code,
        lot_id=row.lot_id,
        lot_code=row.lot_code,
        base_unit=row.base_unit,
        delta=_plain(row.delta),
        exposure_minor=_exposure(row.delta, row.unit_cost_minor),
        currency=row.currency,
        reasons=tuple(row.reasons),
        owner_id=row.owner,
        due_at=row.due_at,
        # Every caller asks for open cases. A summary may ask about an earlier time.
        state="open",
        counted_at=row.cutoff,
        opened_at=row.created_at,
    )


# A newer count of the lot carries what is still missing. The case of an older one can
# never be corrected any more, so it is history and no open work. The newest counts are
# worked out once. Looked up for each case, a long history took too long.
def _newest(until: str = "") -> str:
    return f"""
        SELECT DISTINCT ON (l.operator_id, l.site_id, l.entity_key, l.lot_id)
               l.operator_id, l.site_id, l.entity_key, l.id
        FROM public.count_line l
        CROSS JOIN LATERAL (SELECT s.cutoff FROM public.count_snapshot s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
                  = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id) LIMIT 1) s
        {until}
        ORDER BY l.operator_id, l.site_id, l.entity_key, l.lot_id,
                 s.cutoff DESC, l.created_at DESC, l.id DESC"""


# A comparison with a list, which stays quick when the database expects a single row.
_LATEST = """((c.operator_id, c.site_id, c.entity_key, c.line_id) IN (
    SELECT n.operator_id, n.site_id, n.entity_key, n.id FROM newest n)) IS TRUE"""


def cases_at(conn: Connection, cutoff: datetime) -> list[VarianceCase]:
    """Every case open at that time, on the caller's scoped transaction.

    A later correction or reversal does not change the answer.
    """
    return [
        _case(row)
        for row in conn.execute(
            text(
                f"""WITH newest AS MATERIALIZED (
                    {_newest("WHERE l.created_at <= :cutoff")}
                    ), chosen AS MATERIALIZED (
                    SELECT c.* FROM public.variance_case c
                    WHERE c.created_at <= :cutoff AND {_LATEST} AND coalesce((
                        SELECT a.reverses_id IS NOT NULL
                        FROM public.adjustment_decision d
                        JOIN public.adjustment a
                          ON (a.operator_id, a.site_id, a.entity_key, a.id)
                             = (d.operator_id, d.site_id, d.entity_key, d.adjustment_id)
                        WHERE (a.operator_id, a.site_id, a.entity_key, a.case_id)
                              = (c.operator_id, c.site_id, c.entity_key, c.id)
                          AND d.verdict = 'approve' AND d.created_at <= :cutoff
                        ORDER BY d.created_at DESC LIMIT 1), true)
                    ) {_DETAILS} ORDER BY c.due_at, c.id"""
            ),
            {"cutoff": cutoff},
        )
    ]


def read_cases(
    access: Access,
    subject: str,
    binding: Binding,
    cursor: str | None = None,
    limit: int = 100,
) -> CasePage:
    """Open cases, the earliest due first."""
    access.read(subject, binding, "variance.read")
    if not 0 < limit <= MAX_PAGE:
        raise Refused(422, "invalid_limit", ("limit",))
    params: dict[str, object] = {"limit": limit + 1}
    after = ""
    if cursor is not None:
        due, case = _decode_cursor(cursor)
        after = " AND (c.due_at, c.id) > (:due, CAST(:case AS uuid))"
        params.update(due=due, case=case)
    with scoped_transaction(access.engine, binding.scope) as conn:
        # One statement, so the total and the page show the same moment. An empty
        # page still returns one row, which holds the total alone.
        found: list[Any] = list(
            conn.execute(
                text(
                    """
                    WITH newest AS MATERIALIZED ("""
                    + _newest()
                    + """), chosen AS MATERIALIZED (
                    SELECT c.* FROM public.variance_case c
                    WHERE c.state = 'open' AND """
                    + _LATEST
                    + after
                    + f""" ORDER BY c.due_at, c.id LIMIT :limit
                    ), page AS ({_DETAILS})
                    SELECT (SELECT count(*) FROM public.variance_case c
                            WHERE c.state = 'open' AND {_LATEST}) AS total, page.*
                    FROM (SELECT) AS one LEFT JOIN page ON true
                    ORDER BY page.due_at, page.id"""
                ),
                params,
            )
        )
    rows = [row for row in found if row.id is not None]
    page = rows[:limit]
    return CasePage(
        open_cases=found[0].total,
        cases=tuple(_case(row) for row in page),
        next_cursor=_encode_cursor(page[-1].due_at, page[-1].id)
        if len(rows) > limit
        else None,
    )
