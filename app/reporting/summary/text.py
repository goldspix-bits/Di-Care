"""Total a summary and put it into words, without any storage."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from app.finance.comparison.contracts import Review
from app.reporting.metrics.contracts import MetricRun, MetricValue
from app.reporting.metrics.rules import Metric
from app.reporting.summary.contracts import (
    Billing,
    BillingCounts,
    BillingItem,
    Exposure,
    Summary,
)
from app.reporting.summary.pdf import Line
from app.stock.counts.contracts import VarianceCase

_METRICS: dict[Metric, str] = {
    "verified_coverage": "Every dialyzer scanned",
    "unverified_capture": "Dialyzer recorded without a scan",
    "no_recorded_use": "No dialyzer recorded",
}

# More digits than any sum of these amounts has. The default rounds after 28.
_EXACT = Context(prec=200)
_HUNDREDTHS = {"EUR", "GBP", "INR", "USD"}


@dataclass(frozen=True)
class BillingFacts:
    """Reviews as they stood at the cutoff, and delivered sessions of the week without
    one. A comparison from before the care ended is none, and does not count twice."""

    reviews: tuple[Review, ...]
    not_compared: frozenset[UUID]


def exposures(cases: Iterable[VarianceCase]) -> tuple[Exposure, ...]:
    totals: dict[str, Decimal] = {}
    with localcontext(_EXACT):
        for case in cases:
            if case.exposure_minor is not None and case.currency is not None:
                amount = Decimal(case.exposure_minor)
                totals[case.currency] = totals.get(case.currency, Decimal(0)) + amount
    return tuple(
        Exposure(currency=currency, minor=format(total, "f"))
        for currency, total in sorted(totals.items())
    )


def _billing(run: MetricRun, facts: BillingFacts) -> Billing:
    week = dict.fromkeys(BillingCounts.model_fields, 0)
    items = []
    for review in facts.reviews:
        # A session belongs to the day on which care started, as in the metrics.
        day = review.delivered_on or review.booked_date
        fresh = review.session_id not in facts.not_compared
        if fresh and run.week_start <= day <= run.week_end:
            week[review.state] += 1
        if review.state == "matched" or review.state == "pending":
            continue
        invoice = review.invoice
        items.append(
            BillingItem(
                source_booking_id=review.source_booking_id,
                booked_date=review.booked_date,
                delivered_on=review.delivered_on,
                state=review.state,
                reasons=review.reasons,
                due_on=review.due_on,
                expected_amount_minor=review.expected_amount_minor,
                expected_currency=review.expected_currency,
                invoiced_amount_minor=invoice.amount_minor if invoice else None,
                invoiced_currency=invoice.currency if invoice else None,
            )
        )
    return Billing(
        week=BillingCounts(**week),
        not_compared=len(facts.not_compared),
        outstanding=len(items),
        items=tuple(items),
        last_compared=max((r.compared_at for r in facts.reviews), default=None),
    )


def build(
    site_code: str,
    timezone: str,
    run: MetricRun,
    cases: Sequence[VarianceCase],
    billing: BillingFacts,
) -> Summary:
    zone = ZoneInfo(timezone)
    return Summary(
        site_code=site_code,
        timezone=timezone,
        run=run,
        opened_in_week=sum(
            run.week_start <= case.counted_at.astimezone(zone).date() <= run.week_end
            for case in cases
        ),
        outstanding=len(cases),
        past_due=sum(case.due_at < run.cutoff for case in cases),
        without_cost=sum(case.exposure_minor is None for case in cases),
        exposure=exposures(cases),
        cases=tuple(cases),
        billing=_billing(run, billing),
    )


def digest(summary: Summary) -> str:
    return sha256(summary.model_dump_json().encode()).hexdigest()


def _day(value: date) -> str:
    # Month names must not depend on the server's language.
    months = "January February March April May June July August September October November December"
    return f"{value.day} {months.split()[value.month - 1]} {value.year}"


def _money(currency: str, minor: str) -> str:
    if currency in _HUNDREDTHS:
        with localcontext(_EXACT):
            return f"{currency} {Decimal(minor) / 100:,.2f}"
    # Not every currency has two decimals. Do not guess.
    return f"{currency} {minor} in its smallest unit"


def _share(value: MetricValue) -> str:
    if value.numerator is None or value.denominator is None:
        return "Unknown. No roster or care is known for this week."
    if value.denominator == 0:
        return "No delivered sessions, so there is no percentage."
    share = Decimal(100 * value.numerator) / value.denominator
    return f"{value.numerator} of {value.denominator} ({share:.1f}%)"


def _amount(minor: int | None, currency: str | None) -> str | None:
    return None if minor is None or currency is None else _money(currency, str(minor))


def _describe_billing(billing: Billing) -> list[Line]:
    lines = [Line(""), Line("Billing for sessions in this week", "heading")]
    if billing.last_compared is None:
        lines.append(Line("No billing comparison was recorded before that time."))
    else:
        week = billing.week
        lines += [
            Line(f"Matched: {week.matched}"),
            Line(f"Waiting for an invoice: {week.pending}"),
            Line(f"Invoice overdue: {week.overdue}"),
            Line(f"Different from the delivered session: {week.mismatch}"),
            Line(f"Could not be compared: {week.unavailable}"),
        ]
    if billing.not_compared:
        noun = "session has" if billing.not_compared == 1 else "sessions have"
        lines.append(
            Line(f"{billing.not_compared} delivered {noun} not been compared yet.")
        )
    if billing.items:
        lines += [
            Line(""),
            Line("Billing to review at that time, from any week", "heading"),
        ]
    for item in billing.items:
        day = (
            f"booked for {_day(item.booked_date)}"
            if item.delivered_on is None
            else f"delivered {_day(item.delivered_on)}"
        )
        reasons = ", ".join(
            "billed but not delivered"
            if reason == "not_delivered"
            else reason.replace("_", " ")
            for reason in item.reasons
        )
        if item.state == "overdue" and item.due_on is not None:
            finding = f"Invoice was due {_day(item.due_on)}."
        else:
            label = "Different" if item.state == "mismatch" else "Cannot compare"
            finding = f"{label}: {reasons}."
        expected = _amount(item.expected_amount_minor, item.expected_currency)
        invoiced = _amount(item.invoiced_amount_minor, item.invoiced_currency)
        if invoiced is not None:
            billed = f"Invoiced {invoiced}."
        elif item.state == "overdue":
            billed = "No invoice."
        else:
            billed = "Invoiced amount unknown."
        lines += [
            Line(""),
            Line(f"Booking {item.source_booking_id}, {day}. {finding}"),
            Line(
                f"No charge expected. {billed}"
                if "not_delivered" in item.reasons
                else f"Expected {expected or 'amount unknown'}. {billed}"
            ),
        ]
    return lines


def moment(value: datetime | None, timezone: str) -> str:
    if value is None:
        return "nothing recorded"
    local = value.astimezone(ZoneInfo(timezone))
    return f"{_day(local.date())}, {local:%H:%M} ({timezone})"


def describe(summary: Summary) -> list[Line]:
    run, zone = summary.run, ZoneInfo(summary.timezone)

    def when(value: datetime | None) -> str:
        return moment(value, summary.timezone)

    lines = [
        Line(f"Centre summary {summary.site_code}", "title"),
        Line(f"Week: {_day(run.week_start)} to {_day(run.week_end)}"),
        Line(f"Facts up to: {when(run.cutoff)}"),
    ]
    if not run.week_complete:
        lines.append(Line("The week was not over at that time. Figures may change."))
    if run.unresolved_sessions:
        noun = "session has" if run.unresolved_sessions == 1 else "sessions have"
        lines.append(Line(f"{run.unresolved_sessions} {noun} no recorded outcome yet."))
    lines += [Line(""), Line("Dialyzer scans in delivered sessions", "heading")]
    lines += [Line(f"{_METRICS[v.metric]}: {_share(v)}") for v in run.values]
    lines += [
        Line(""),
        Line("Stock count differences open at that time", "heading"),
        Line(f"Open: {summary.outstanding}"),
        Line(f"From counts in this week: {summary.opened_in_week}"),
        Line(f"Past due: {summary.past_due}"),
    ]
    for total in summary.exposure:
        lines.append(Line(f"Estimated exposure: {_money(total.currency, total.minor)}"))
    if summary.without_cost:
        noun = "difference has" if summary.without_cost == 1 else "differences have"
        lines.append(Line(f"{summary.without_cost} open {noun} no known cost."))
    for case in summary.cases:
        late = ". Past due" if case.due_at < run.cutoff else ""
        exposure = (
            "Exposure unknown"
            if case.exposure_minor is None or case.currency is None
            else f"Exposure {_money(case.currency, case.exposure_minor)}"
        )
        due = _day(case.due_at.astimezone(zone).date())
        lines += [
            Line(""),
            Line(
                f"{case.item_code}, lot {case.lot_code}: {case.delta} {case.base_unit}."
                f" {exposure}."
            ),
            Line(f"Reasons: {', '.join(r.replace('_', ' ') for r in case.reasons)}"),
            Line(f"Owner {case.owner_id}, due {due}{late}"),
            Line(f"Case {case.case_id}"),
            Line(f"Count {case.count_id}"),
        ]
    lines += _describe_billing(summary.billing)
    lines += [
        Line(""),
        Line("Sources", "heading"),
        Line(f"Metric run {run.run_id}, definition {run.definition_version}"),
        Line(f"Cutoff in UTC: {run.cutoff.astimezone(UTC).isoformat()}"),
        Line(f"Roster: {when(run.sources.roster)}"),
        Line(f"Sessions: {when(run.sources.sessions)}"),
        Line(f"Uses: {when(run.sources.uses)}"),
        Line(f"Billing comparisons: {when(summary.billing.last_compared)}"),
        Line(f"SHA-256 {digest(summary)}"),
    ]
    return lines
