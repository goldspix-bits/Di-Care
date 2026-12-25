"""Read who should pay, why invoices differ, and how long the late ones wait."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date
from typing import Any, Literal

from app.finance.comparison.service import reviews_at
from app.identity.access import Access, Binding
from app.network import rules
from app.network.contracts import (
    LateMoney,
    MoneyCentre,
    MoneyFigures,
    MoneyTrend,
    NetworkMoney,
    PayerMoney,
    Period,
    ReasonCount,
)
from app.network.service import PLACE, bill, each_centre

Late = Literal["to_7", "to_30", "over_30"]
_LATE: tuple[Late, ...] = ("to_7", "to_30", "over_30")


def waited(due_on: date, today: date) -> Late:
    days = (today - due_on).days
    return "to_7" if days <= 7 else "to_30" if days <= 30 else "over_30"


def figures(reviews: Iterable[Any]) -> MoneyFigures:
    payers: defaultdict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    reasons: Counter[Any] = Counter()
    without = 0
    for review in reviews:
        if review.state == "mismatch":
            reasons.update(review.reasons)
        currency = review.expected_currency
        if review.expected_amount_minor is None or currency is None:
            without += review.delivered_on is not None
            continue
        # The same sums as in the other figures, so that the pages agree.
        tally = rules.Tally()
        bill(tally, review)
        mine = payers[review.payer_code, currency]
        mine["sessions"] += 1
        for (of, column), amount in tally.money.items():
            if of == currency:
                mine[column] += amount
    return MoneyFigures(
        payers=tuple(
            PayerMoney(
                payer=payer,
                currency=currency,
                sessions=sums["sessions"],
                expected_minor=sums["expected_minor"],
                late_minor=sums["late_minor"],
                under_minor=sums["under_minor"],
                over_minor=sums["over_minor"],
            )
            for (payer, currency), sums in sorted(payers.items())
        ),
        reasons=tuple(
            ReasonCount(reason=reason, count=count)
            for reason, count in sorted(
                reasons.items(), key=lambda one: (-one[1], one[0])
            )
        ),
        without_price=without,
    )


def late(reviews: Iterable[Any], today: date) -> tuple[LateMoney, ...]:
    found: defaultdict[tuple[Late, str], list[int]] = defaultdict(list)
    for review in reviews:
        if (
            review.state == "overdue"
            and review.expected_amount_minor is not None
            and review.expected_currency is not None
        ):
            key = waited(review.due_on, today), review.expected_currency
            found[key].append(review.expected_amount_minor)
    return tuple(
        LateMoney(
            days=days,
            currency=currency,
            sessions=len(amounts),
            amount_minor=sum(amounts),
        )
        for (days, currency), amounts in sorted(
            found.items(), key=lambda one: (_LATE.index(one[0][0]), one[0][1])
        )
    )


def read_money(access: Access, subject: str, binding: Binding) -> NetworkMoney:
    clock, scopes = each_centre(access, subject, binding)
    weeks, months = rules.weeks(clock.today), rules.months(clock.today)
    centres = []
    for conn, other in scopes:
        reviews = reviews_at(conn, clock.now)

        def each(periods: tuple[Period, ...], of: Any = reviews) -> Any:
            return tuple(
                figures(
                    one
                    for one in of
                    if period.start
                    <= (one.delivered_on or one.booked_date)
                    <= period.end
                )
                for period in periods
            )

        centres.append(
            MoneyCentre(
                site_id=other.scope.site_id,
                entity_id=other.scope.entity_id,
                name=conn.execute(PLACE).one().name,
                trend=MoneyTrend(weeks=each(weeks), months=each(months)),
                late=late(reviews, clock.today),
            )
        )
    centres.sort(key=lambda one: one.name.casefold())
    return NetworkMoney(
        as_of=clock.now, weeks=weeks, months=months, centres=tuple(centres)
    )
