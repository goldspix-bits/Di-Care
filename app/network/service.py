"""Read every centre where the caller works for the head office. Nothing here writes."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, TypeVar, cast

from sqlalchemy import Connection, text

from app.centre.handover.service import missing_readings
from app.finance.comparison.service import reviews_at
from app.followup.service import count_unassigned
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.network import capacity, rules
from app.network.capacity import Capacity
from app.network.contracts import (
    Action,
    ActionKind,
    Amount,
    Centre,
    Figures,
    Network,
    Period,
    Trend,
)
from app.network.rules import ROLES, Tally
from app.sessions.lifecycle import Refused
from app.stock.counts.service import cases_at

READ = "network.read"
T = TypeVar("T")
# What the clock of this centre says now, or said at another moment.
NOW = text("""
    SELECT m.now, timezone(s.timezone, m.now)::date AS today,
           extract(epoch FROM timezone(s.timezone, m.now)::time) / 3600 AS hours,
           s.timezone AS zone
    FROM public.site s,
         (SELECT coalesce(CAST(:at AS timestamptz), clock_timestamp()) AS now
          OFFSET 0) m
""").bindparams(at=None)
# The same day and the same meaning of a scan as in the weekly figures. A session
# belongs to the day on which care started, or else to the day it was booked for.
_SESSIONS = text("""
    SELECT day, count(*) AS booked,
           count(*) FILTER (WHERE delivered) AS delivered,
           count(*) FILTER (WHERE state = 'missed') AS missed,
           count(*) FILTER (WHERE state = 'cancelled') AS cancelled,
           count(*) FILTER (WHERE delivered AND scanned) AS scanned,
           count(*) FILTER (WHERE delivered AND scanned IS NULL) AS unrecorded
    FROM (
        SELECT s.state, s.state IN ('completed', 'shortened') AS delivered,
               coalesce(timezone(w.timezone, e.observed_at)::date,
                        (r.payload->>'service_date')::date) AS day,
               (SELECT bool_and(u.capture = 'barcode') FROM public.serial_use u
                WHERE (u.operator_id, u.site_id, u.entity_key, u.session_id)
                      = (s.operator_id, s.site_id, s.entity_key, s.id)) AS scanned
        FROM public.care_session s
        JOIN public.site w ON (w.operator_id, w.id) = (s.operator_id, s.site_id)
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
             = (s.operator_id, s.batch_id, s.line)
        LEFT JOIN public.session_event e
          ON (e.operator_id, e.site_id, e.entity_key, e.session_id)
             = (s.operator_id, s.site_id, s.entity_key, s.id) AND e.kind = 'started'
    ) f WHERE day BETWEEN :first AND :last GROUP BY day
""")
_EXPENSES = text("""
    SELECT timezone(w.timezone, e.created_at)::date AS day, e.currency,
           sum(e.amount_minor)::bigint AS amount
    FROM public.expense e
    JOIN public.site w ON (w.operator_id, w.id) = (e.operator_id, e.site_id)
    WHERE e.state = 'approved' AND timezone(w.timezone, e.created_at)::date >= :first
    GROUP BY 1, 2
""")
# A reading adds what the counter gained since the one before. A counter that went
# back was replaced or misread, and adds nothing.
_USED = text("""
    SELECT timezone(w.timezone, x.captured_at)::date AS day, x.kind, x.unit,
           sum(x.gained) AS amount
    FROM (
        SELECT r.operator_id, r.site_id, r.captured_at, m.kind, m.unit,
               r.value - lag(r.value) OVER (
                   PARTITION BY r.meter_id ORDER BY r.captured_at, r.id) AS gained
        FROM public.asset_reading r
        JOIN public.asset_meter m ON (m.operator_id, m.site_id, m.entity_key, m.id)
             = (r.operator_id, r.site_id, r.entity_key, r.meter_id)
        WHERE m.cumulative AND r.review IS NULL
    ) x JOIN public.site w ON (w.operator_id, w.id) = (x.operator_id, x.site_id)
    WHERE x.gained >= 0 AND timezone(w.timezone, x.captured_at)::date >= :first
    GROUP BY 1, 2, 3
""")
# One statement, so one moment for the rights and for the days at every centre. CASE
# sets the scope of a row before its rule is asked. Nothing may follow in the transaction.
_STILL_TRUE = text("""
    SELECT w.n,
           CASE WHEN num_nulls(
               set_config('care.operator_id', w.scope->>'operator_id', true),
               set_config('care.principal_id', w.scope->>'principal_id', true),
               set_config('care.site_id', w.scope->>'site_id', true),
               set_config('care.entity_id', coalesce(w.scope->>'entity_id', 'site'), true),
               set_config('care.assignment_id', w.scope->>'assignment_id', true),
               set_config('care.relation', w.scope->>'relation', true),
               set_config('care.policy_model', w.scope->>'policy_model', true)
           ) = 0 THEN public.scope_active() END AS active,
           ARRAY(SELECT timezone(u.zone, statement_timestamp())::date
                 FROM unnest(CAST(:zones AS text[])) WITH ORDINALITY u(zone, n)
                 ORDER BY n) AS days
    FROM jsonb_array_elements(CAST(:scopes AS jsonb)) WITH ORDINALITY w(scope, n)
""")
PLACE = text("""
    SELECT coalesce((SELECT place_name FROM public.place_setting
                     ORDER BY revision DESC LIMIT 1), s.local_key) AS name,
           (SELECT max(created_at) FROM public.session_event
            WHERE kind <> 'drafted') AS last_recorded_at
    FROM public.site s
""")
# Tasks that name a person, one row for each person.
_TASKS = text("""
    SELECT 'fault_late' AS kind, owner_id, count(*) AS n, min(due_at) AS due_at
    FROM public.asset_fault WHERE return_event_id IS NULL AND due_at < :now GROUP BY 2
    UNION ALL
    SELECT 'follow_up_late', f.owner_id, count(*), min(f.due_at)
    FROM (SELECT DISTINCT ON (link_id) state, due_at, owner_id FROM public.follow_up
          ORDER BY link_id, revision DESC) f
    WHERE f.state IN ('open', 'proposed') AND f.due_at < :now GROUP BY 2
    UNION ALL
    SELECT 'handover_late', owner_id, count(*), min(due_at)
    FROM public.handover_task
    WHERE closed_event_id IS NULL AND due_at < :now GROUP BY 2
""")
_WAITING = text("""
    SELECT 'loop_held' AS kind, count(DISTINCT loop_id) AS n,
           min(opened_at) AS due_at
    FROM public.loop_hold WHERE release_event_id IS NULL
    UNION ALL
    SELECT 'stock_correction_waits', count(*), min(created_at)
    FROM public.adjustment WHERE state = 'open'
""")
_OPEN_EXPENSES = text("""
    SELECT currency, count(*) AS n, sum(abs(amount_minor))::bigint AS amount,
           min(created_at) AS due_at
    FROM public.expense WHERE state = 'open' GROUP BY currency ORDER BY currency
""")


@dataclass
class Part:
    """What one centre gives to the page."""

    centre: Centre
    actions: list[Action]
    weeks: list[Tally]
    months: list[Tally]
    capacity: Capacity


def each_centre(
    access: Access, subject: str, binding: Binding
) -> tuple[Any, Iterator[tuple[Connection, Binding]]]:
    """The time at the selected centre, and a transaction in each centre in turn."""
    access.read(subject, binding, READ)
    with scoped_transaction(access.engine, binding.scope) as conn:
        clock = conn.execute(NOW).one()

    def walk() -> Iterator[tuple[Connection, Binding]]:
        seen = set()
        for other in access.held(subject):
            scope = other.scope
            place = scope.site_id, scope.entity_id
            if scope.operator_id != binding.scope.operator_id or place in seen:
                continue
            try:
                access.read(subject, other, READ)
            except PermissionError:
                continue
            seen.add(place)
            # Its figures belong together, so all of them are from one moment.
            with scoped_transaction(access.engine, scope, one_moment=True) as conn:
                yield conn, other

    return clock, walk()


def _periods(clock: Any) -> Any:
    return rules.weeks(clock.today), rules.months(clock.today)


def each_part(
    access: Access,
    subject: str,
    binding: Binding,
    part: Callable[[Connection, Binding, Any], T],
) -> tuple[Any, list[T], list[Any]]:
    """The part of each centre by its own clock, as the job makes them.

    All clocks are read at one moment, so equal centres have equal hours.

    Where another week or month has begun already, or not yet, the figures do not fit
    into the columns of this page. It only counts such a centre, for some hours.
    The clocks of all centres are for `still_true`.
    """
    clock, scopes = each_centre(access, subject, binding)
    parts, clocks = [], [clock]
    for conn, other in scopes:
        own = conn.execute(NOW, {"at": clock.now}).one()
        clocks.append(own)
        if _periods(own) == _periods(clock):
            parts.append(part(conn, other, own))
    return clock, parts, clocks


def still_true(
    access: Access,
    subject: str,
    binding: Binding,
    places: Iterable[Any],
    clocks: Iterable[Any],
) -> None:
    """Ask once more, when the answer is complete. It names centres read before others.

    The database answers for all of them in one statement: may each still be shown, and
    is it still the day there for which its figures were made?
    """
    clocks = list(clocks)
    scopes = [
        one.scope
        for one in access.allowed(
            [
                one
                for one in access.held(subject)
                if one.scope.operator_id == binding.scope.operator_id
            ],
            READ,
        )
    ]
    asked = [
        {name: value and str(value) for name, value in one.keys().items()}
        | {"relation": one.relation or "", "policy_model": one.policy_model or ""}
        for one in scopes
    ]
    with scoped_transaction(access.engine, binding.scope) as conn:
        rows = conn.execute(
            _STILL_TRUE,
            {"scopes": json.dumps(asked), "zones": [one.zone for one in clocks]},
        ).all()
    now = {
        (scopes[row.n - 1].site_id, scopes[row.n - 1].entity_id)
        for row in rows
        if row.active
    }
    if any((one.site_id, one.entity_id) not in now for one in places) or any(
        row.days != [one.today for one in clocks] for row in rows
    ):
        raise Refused(503, "access_changing", retry="later")


def read_network(access: Access, subject: str, binding: Binding) -> Network:
    """Each centre is read under its own assignment. One that refuses is left out.

    If the access service gives no answer, the whole request fails.
    """
    clock, parts, clocks = each_part(access, subject, binding, part)
    page = combine(parts, clock).model_copy(
        update={"waiting": len(clocks) - 1 - len(parts)}
    )
    still_true(access, subject, binding, page.centres, clocks)
    return page


def combine(found: Iterable[Part], clock: Any) -> Network:
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    centres = sorted(found, key=lambda one: one.centre.name.casefold())
    # A station of two entities at one site is one station of the total.
    twice = {
        day: Tally(station_days=-one.station_days, fault_hours=-one.fault_hours)
        for day, one in capacity.counted_twice(
            (one.capacity for one in centres)
        ).items()
    }

    def total(
        each: list[list[Tally]], periods: tuple[Period, ...]
    ) -> Iterator[Figures]:
        for n, less in enumerate(rules.gather(twice, periods)):
            tallies = [one[n] for one in each]
            sites = {
                one.centre.site_id
                for one, tally in zip(centres, tallies, strict=True)
                if tally.booked
            }
            yield rules.figures([*tallies, less], len(sites))

    return Network(
        as_of=clock.now,
        scan_target=rules.SCAN_TARGET,
        weeks=weeks,
        months=months,
        total=Trend(
            weeks=tuple(total([one.weeks for one in centres], weeks)),
            months=tuple(total([one.months for one in centres], months)),
        ),
        centres=tuple(one.centre for one in centres),
        actions=rules.in_order(a for one in centres for a in one.actions),
    )


def part(conn: Connection, binding: Binding, clock: Any) -> Part:
    weeks, months, now = rules.weeks(clock.today), rules.months(clock.today), clock.now
    first, last = min(weeks[0].start, months[0].start), months[-1].end
    place = conn.execute(PLACE).one()
    reviews = reviews_at(conn, now)
    has = capacity.stations(conn)
    faults = capacity.faults(conn, first)
    days = _days(conn, first, last, len(has), faults, reviews)
    by_week, by_month = rules.gather(days, weeks), rules.gather(days, months)
    centre = Centre(
        site_id=binding.scope.site_id,
        entity_id=binding.scope.entity_id,
        name=place.name,
        trend=Trend(
            weeks=tuple(rules.figures([one]) for one in by_week),
            months=tuple(rules.figures([one]) for one in by_month),
        ),
        last_recorded_at=place.last_recorded_at,
    )
    actions = _actions(conn, binding, now, reviews, by_week)
    care = frozenset(day for day, one in days.items() if one.delivered)
    shared = Capacity(
        binding.scope.site_id, has, care, faults, clock.today, Decimal(clock.hours)
    )
    return Part(centre, actions, by_week, by_month, shared)


def _days(
    conn: Connection,
    first: date,
    last: date,
    stations: int,
    faults: dict[date, capacity.Spans],
    reviews: list[Any],
) -> dict[date, Tally]:
    days: defaultdict[date, Tally] = defaultdict(Tally)
    for facts in conn.execute(_SESSIONS, {"first": first, "last": last}).mappings():
        tally = days[facts["day"]]
        for name, value in facts.items():
            if name != "day":
                setattr(tally, name, value)
        tally.station_days = stations if tally.delivered else 0
    for review in reviews:
        tally = days[review.delivered_on or review.booked_date]
        bill(tally, review)
    for row in conn.execute(_EXPENSES, {"first": first}):
        days[row.day].money[row.currency, "expenses_minor"] += row.amount
    for row in conn.execute(_USED, {"first": first}):
        days[row.day].used[row.kind, row.unit] += row.amount
    for day, spans in faults.items():
        days[day].fault_hours = capacity.hours(spans)
    return days


def bill(tally: Tally, review: Any) -> None:
    match review.state:
        case "matched":
            tally.billing_matched += 1
        case "mismatch":
            tally.billing_differs += 1
        case "overdue":
            tally.billing_late += 1
        case "unavailable":
            tally.billing_unknown += 1
    expected, currency = review.expected_amount_minor, review.expected_currency
    if expected is not None and currency is not None:
        tally.money[currency, "expected_minor"] += expected
        if review.state == "overdue":
            tally.money[currency, "late_minor"] += expected
    invoice = review.invoice
    if invoice is None or invoice.amount_minor is None or invoice.currency is None:
        return
    tally.money[invoice.currency, "invoiced_minor"] += invoice.amount_minor
    if expected is not None and invoice.currency == currency:
        gap = expected - invoice.amount_minor
        if gap:
            tally.money[currency, "under_minor" if gap > 0 else "over_minor"] += abs(
                gap
            )


def _actions(
    conn: Connection,
    binding: Binding,
    now: datetime,
    reviews: list[Any],
    weeks: list[Tally],
) -> list[Action]:
    names: dict[Any, str] = {}
    roles: defaultdict[str, list[str]] = defaultdict(list)
    for row in conn.execute(text("SELECT * FROM public.colleagues()")):
        names[row.principal_id] = row.person_name
        roles[row.relation].append(row.person_name)
    found: list[Action] = []

    def add(
        kind: ActionKind,
        count: int,
        due_at: datetime | None = None,
        amounts: dict[str, int] | None = None,
        owner: Any = None,
        **more: Any,
    ) -> None:
        if not count:
            return
        # Somebody who left can own nothing. The manager has to pass it on.
        person = names.get(owner)
        found.append(
            Action(
                kind=kind,
                priority=cast(Any, rules.priority(kind)),
                site_id=binding.scope.site_id,
                entity_id=binding.scope.entity_id,
                count=count,
                due_at=due_at,
                amounts=tuple(
                    Amount(currency=currency, amount_minor=amount)
                    for currency, amount in sorted((amounts or {}).items())
                ),
                owners=(person,)
                if person
                else tuple(roles[ROLES.get(kind, "manager")]),
                owner_by="task" if person else "role",
                **more,
            )
        )

    for row in conn.execute(_TASKS, {"now": now}):
        add(row.kind, row.n, row.due_at, owner=row.owner_id)
    for row in conn.execute(_WAITING):
        add(row.kind, row.n, row.due_at)
    loops = conn.scalars(text("SELECT DISTINCT loop_id FROM public.centre_station"))
    add("reading_missing", len(missing_readings(conn, sorted(loops))))
    add("follow_up_missing", count_unassigned(conn))
    _money_actions(conn, now, reviews, add)
    before, last = weeks[-3], weeks[-2]
    if rules.low(last):
        add(
            "scans_low",
            last.delivered - last.scanned,
            percent=rules.percent(last),
            percent_before=rules.percent(before),
        )
    return found


def _money_actions(
    conn: Connection, now: datetime, reviews: list[Any], add: Any
) -> None:
    for state, kind in (("overdue", "invoice_late"), ("mismatch", "invoice_differs")):
        chosen = [review for review in reviews if review.state == state]
        amounts: defaultdict[str, int] = defaultdict(int)
        for review in chosen:
            tally = Tally()
            bill(tally, review)
            for (currency, column), value in tally.money.items():
                if column in ("late_minor", "under_minor", "over_minor"):
                    amounts[currency] += value
        add(kind, len(chosen), None, amounts)
    late: defaultdict[Any, list[Any]] = defaultdict(list)
    for case in cases_at(conn, now):
        if case.due_at < now:
            late[case.owner_id].append(case)
    for owner, cases in late.items():
        worth: defaultdict[str, int] = defaultdict(int)
        for case in cases:
            if case.exposure_minor is not None and case.currency is not None:
                worth[case.currency] += round(abs(Decimal(case.exposure_minor)))
        add("stock_late", len(cases), min(c.due_at for c in cases), worth, owner)
    rows = conn.execute(_OPEN_EXPENSES).all()
    add(
        "expense_waits",
        sum(row.n for row in rows),
        min((row.due_at for row in rows), default=None),
        {row.currency: row.amount for row in rows},
    )
