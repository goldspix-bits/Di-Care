"""Total a summary and put it into words, without any storage."""

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from zoneinfo import ZoneInfo

from app.reporting.metrics.contracts import MetricRun, MetricValue
from app.reporting.metrics.rules import Metric
from app.reporting.summary.contracts import Exposure, Summary
from app.reporting.summary.pdf import Line
from app.stock.counts.contracts import VarianceCase

_METRICS: dict[Metric, str] = {
    "verified_coverage": "Every dialyzer scanned",
    "unverified_capture": "Dialyzer recorded without a scan",
    "no_recorded_use": "No dialyzer recorded",
}

_HUNDREDTHS = {"EUR", "GBP", "INR", "USD"}


def exposures(cases: Iterable[VarianceCase]) -> tuple[Exposure, ...]:
    totals: dict[str, Decimal] = {}
    for case in cases:
        if case.exposure_minor is not None and case.currency is not None:
            amount = Decimal(case.exposure_minor)
            totals[case.currency] = totals.get(case.currency, Decimal(0)) + amount
    return tuple(
        Exposure(currency=currency, minor=format(total, "f"))
        for currency, total in sorted(totals.items())
    )


def build(
    site_code: str, timezone: str, run: MetricRun, cases: Sequence[VarianceCase]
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
    )


def digest(summary: Summary) -> str:
    return sha256(summary.model_dump_json().encode()).hexdigest()


def _day(value: date) -> str:
    # Month names must not depend on the server's language.
    months = "January February March April May June July August September October November December"
    return f"{value.day} {months.split()[value.month - 1]} {value.year}"


def _money(currency: str, minor: str) -> str:
    if currency in _HUNDREDTHS:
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


def describe(summary: Summary) -> list[Line]:
    run, zone = summary.run, ZoneInfo(summary.timezone)

    def moment(value: datetime | None) -> str:
        if value is None:
            return "nothing recorded"
        local = value.astimezone(zone)
        return f"{_day(local.date())}, {local:%H:%M} ({summary.timezone})"

    lines = [
        Line(f"Centre summary {summary.site_code}", "title"),
        Line(f"Week: {_day(run.week_start)} to {_day(run.week_end)}"),
        Line(f"Facts up to: {moment(run.cutoff)}"),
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
    lines += [
        Line(""),
        Line("Sources", "heading"),
        Line(f"Metric run {run.run_id}, definition {run.definition_version}"),
        Line(f"Cutoff in UTC: {run.cutoff.astimezone(UTC).isoformat()}"),
        Line(f"Roster: {moment(run.sources.roster)}"),
        Line(f"Sessions: {moment(run.sources.sessions)}"),
        Line(f"Uses: {moment(run.sources.uses)}"),
        Line(f"SHA-256 {digest(summary)}"),
    ]
    return lines
