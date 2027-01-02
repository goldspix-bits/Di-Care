"""Match a question to one approved list, and answer from that list.

The reading service only names a topic and a week. It gets no figure, writes no
query and does nothing. Each list checks the rights of whoever asks, at each site.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.assist.gateway import Reader, Unavailable, Unreadable
from app.assist.questions.contracts import Answer, AnswerLine, Question, Topic
from app.centre.handover.service import read_shift
from app.finance.comparison.service import read_reviews
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.reporting.digest.service import read_rollup
from app.stock.counts.service import MAX_PAGE, read_cases

TOPICS: dict[Topic, str] = {
    "stock_difference": "Which site had the largest stock difference?",
    "scan_coverage": "Where did scan coverage fall?",
    "next_shift": "What is at risk next shift?",
    "billing_review": "Which services need review?",
}
_WEEKLY = {"stock_difference", "scan_coverage"}
_GAPS = {
    "roster_missing": "There is no roster.",
    "stations_short": "There are not enough usable stations.",
    "kits_short": "There are not enough kits.",
    "kits_unknown": "Nobody chose a kit, so the kits are not known.",
    "staff_short": "There are not enough staff.",
    "staff_unknown": "Nobody counted the staff.",
    "release_blocked": "A water loop is not released.",
    "release_unknown": "The release of a water loop is not known.",
    "readings_missing": "Readings are missing.",
}


def _money(minor: int, currency: str) -> str:
    return f"{currency} {minor // 100:,}.{minor % 100:02d}"


def _points(tenths: int) -> str:
    return f"{abs(tenths) // 10}.{abs(tenths) % 10}"


def _today(access: Access, binding: Binding) -> tuple[date, datetime, str]:
    with scoped_transaction(access.engine, binding.scope) as conn:
        row: Any = conn.execute(
            text("""SELECT timezone(timezone, clock_timestamp())::date AS today,
                           clock_timestamp() AS now, timezone FROM public.site""")
        ).one()
    return row.today, row.now, row.timezone


def ask(
    access: Access, subject: str, binding: Binding, reader: Reader, question: Question
) -> Answer:
    access.read(subject, binding, "assist.ask")
    today, now, _ = _today(access, binding)
    this = today - timedelta(days=today.weekday())
    weeks = tuple(this - timedelta(days=7 * n) for n in (1, 2, 3))
    model = reader.model

    def decline(why: str) -> Answer:
        known = " ".join(TOPICS.values())
        return Answer(
            outcome="declined", topic=None, text=f"{why} You can ask: {known}",
            model=model,
        )  # fmt: skip

    try:
        topic, period = understood(reader.understand(question.text))
    except Unavailable:
        return decline("Questions cannot be read now. Use the lists as usual.")
    except Unreadable:
        return decline("This question is not one of the approved ones.")
    week = question.week_start or {
        "last_week": weeks[0],
        "week_before_last": weeks[1],
    }.get(period or "")
    if topic in _WEEKLY:
        if week is None:
            return Answer(
                outcome="clarify", topic=topic, text="For which week?", weeks=weeks,
                model=model,
            )  # fmt: skip
        if week.weekday() or week >= this:
            return decline("Name a week that is over. It starts on a Monday.")
    try:
        if topic == "stock_difference":
            assert week
            return _stock(access, subject, binding, model, week, now)
        if topic == "scan_coverage":
            assert week
            return _coverage(access, subject, binding, model, week, now)
        if topic == "next_shift":
            return _shift(access, subject, binding, model, today)
        return _billing(access, subject, binding, model, now)
    except PermissionError:
        # Nothing about the list itself, so that no total slips out.
        return decline("Your role does not include this list.")


def understood(answer: object) -> tuple[Topic, str | None]:
    if not isinstance(answer, dict) or set(answer) != {"topic", "period"}:
        raise Unreadable
    topic, period = answer["topic"], answer["period"]
    if topic not in TOPICS or period not in (None, "last_week", "week_before_last"):
        raise Unreadable
    return topic, period


def _stock(
    access: Access,
    subject: str,
    binding: Binding,
    model: str,
    week: date,
    now: datetime,
) -> Answer:
    access.read(subject, binding, "variance.read")
    end = week + timedelta(days=7)
    found = []
    seen = set()
    for other in access.held(subject):
        scope = other.scope
        place = scope.site_id, scope.entity_id
        if scope.operator_id != binding.scope.operator_id or place in seen:
            continue
        try:
            code = access.read(subject, other, "variance.read")
        except PermissionError:
            continue
        seen.add(place)
        # The week begins at midnight of each centre.
        zone = ZoneInfo(_today(access, other)[2])
        sums: dict[str, Decimal] = defaultdict(Decimal)
        cases = unknown = 0
        cursor = None
        while True:
            page = read_cases(access, subject, other, cursor, MAX_PAGE)
            for case in page.cases:
                if not week <= case.counted_at.astimezone(zone).date() < end:
                    continue
                cases += 1
                if case.exposure_minor is None or case.currency is None:
                    unknown += 1
                else:
                    sums[case.currency] += abs(Decimal(case.exposure_minor))
            cursor = page.next_cursor
            if cursor is None:
                break
        found.append(
            (
                code,
                scope.site_id,
                cases,
                unknown,
                {c: round(v) for c, v in sums.items()},
            )
        )
    currencies = {name for *_, sums in found for name in sums}
    # Amounts in two currencies are never compared.
    single = next(iter(currencies)) if len(currencies) == 1 else None
    # A centre whose amounts nobody knows comes last. Its value is not zero.
    order = sorted(
        found,
        key=lambda f: (
            single is not None and single not in f[4],
            -f[4].get(single or "", 0),
            f[0],
        ),
    )
    lines = tuple(
        AnswerLine(
            site_id=site,
            text=f"{code}: {cases} open, "
            + (
                " and ".join(_money(v, c) for c, v in sorted(sums.items()))
                or "no known value"
            )
            + (f", {unknown} without a known cost" if unknown else ""),
        )
        for code, site, cases, unknown, sums in order
    )
    if single is None:
        head = (
            "The values are in different currencies, so they are not ranked."
            if currencies
            else "No open difference of this week has a known value."
        )
    else:
        code, *_, worth = order[0]
        head = (
            f"{code} has the largest open difference: {_money(worth[single], single)}."
        )
    return Answer(
        outcome="answered", topic="stock_difference", lines=lines, week_start=week,
        text=f"{head} This is an estimate of what is open, not a confirmed loss.",
        as_of=now, screen="Stock", model=model,
    )  # fmt: skip


def _coverage(
    access: Access,
    subject: str,
    binding: Binding,
    model: str,
    week: date,
    now: datetime,
) -> Answer:
    def shares(start: date) -> tuple[dict[Any, tuple[str, int, int]], int | None]:
        rollup = read_rollup(access, subject, binding, start)
        return {
            (c.site_id, c.entity_id): (c.site_code, v.numerator, v.denominator)
            for c in rollup.centres
            for v in c.values
            if v.metric == "verified_coverage"
            and v.numerator is not None
            and v.denominator
        }, rollup.definition_version

    (new, version), (old, earlier) = shares(week), shares(week - timedelta(days=7))
    if version != earlier:
        # Figures under two definitions are never compared.
        old = {}
    lines, fell = [], 0
    for place, (code, n, d) in sorted(new.items(), key=lambda item: item[1][0]):
        share = (n * 2000 + d) // (d * 2)
        text_ = f"{code}: {n} of {d} sessions, {_points(share)}%"
        if place in old:
            _, m, e = old[place]
            before = (m * 2000 + e) // (e * 2)
            fell += share < before
            change = (
                "as before"
                if share == before
                else f"{'down' if share < before else 'up'} {_points(share - before)} points"
            )
            text_ += f", {change} from {m} of {e}"
        else:
            text_ += ", with no comparable week before"
        lines.append(AnswerLine(site_id=place[0], text=text_ + "."))
    if not new:
        head = "There is no weekly report with a figure for this week."
    elif not old:
        head = "There is no comparable week before, so no change is known."
    else:
        head = f"Scan coverage fell at {fell} of {len(new)} sites."
    return Answer(
        outcome="answered", topic="scan_coverage", text=head, lines=tuple(lines),
        week_start=week, as_of=now, screen="Weekly report", model=model,
    )  # fmt: skip


def _shift(
    access: Access, subject: str, binding: Binding, model: str, today: date
) -> Answer:
    access.read(subject, binding, "handover.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        row: Any = conn.execute(
            text("""SELECT (r.payload->>'service_date')::date AS day,
                           r.payload->>'shift_code' AS shift
                    FROM public.care_session s JOIN public.import_row r
                      ON (r.operator_id, r.batch_id, r.line)
                         = (s.operator_id, s.batch_id, s.line)
                    WHERE s.state = 'draft'
                      AND (r.payload->>'service_date')::date >= :today
                    ORDER BY 1, 2 LIMIT 1"""),
            {"today": today},
        ).one_or_none()
    if row is None:
        return Answer(
            outcome="answered", topic="next_shift", screen="Centre", model=model,
            text="No shift is booked from today on, so nothing can be said about it.",
        )  # fmt: skip
    seen = read_shift(access, subject, binding, row.day, row.shift, None)
    late = sum(task.due_at < seen.as_of for task in seen.tasks)
    lines = [_GAPS[gap] for gap in seen.gaps]
    if seen.tasks:
        lines.append(f"Open handover tasks: {len(seen.tasks)}, {late} past due.")
    return Answer(
        outcome="answered", topic="next_shift", as_of=seen.as_of, screen="Centre",
        text=f"Next is {row.shift} on {row.day}, with {seen.bookings or 0} bookings. "
        + (f"{len(lines)} points need attention." if lines else "Nothing is open."),
        lines=tuple(AnswerLine(text=line) for line in lines), model=model,
    )  # fmt: skip


def _billing(
    access: Access, subject: str, binding: Binding, model: str, now: datetime
) -> Answer:
    page = read_reviews(access, subject, binding, None, None, 1)
    counts = page.counts
    texts = {
        "mismatch": "differ from their invoice",
        "overdue": "have no invoice, and it is late",
        "unavailable": "cannot be compared yet",
    }
    lines = tuple(
        AnswerLine(text=f"{counts.get(state, 0)} {words}.")  # type: ignore[call-overload]
        for state, words in texts.items()
        if counts.get(state, 0)  # type: ignore[call-overload]
    )
    total = sum(counts.get(state, 0) for state in texts)  # type: ignore[call-overload]
    return Answer(
        outcome="answered", topic="billing_review", lines=lines, as_of=now,
        text=f"{total} services need review." if total else "No service needs review.",
        screen="Billing", model=model,
    )  # fmt: skip
