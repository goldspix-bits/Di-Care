import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.finance.comparison.contracts import InvoiceView, Review
from app.finance.contracts.pricing import ServiceDisposition
from app.identity.access import FixedRoles
from app.reporting.metrics.contracts import MetricRun, MetricValue, Watermarks
from app.reporting.summary.contracts import Exposure, Summary
from app.reporting.summary.text import BillingFacts, build, describe, digest, exposures
from app.stock.counts.contracts import VarianceCase

CUTOFF = datetime(2026, 1, 12, 3, 30, tzinfo=UTC)


def case(number: int, **change: Any) -> VarianceCase:
    return VarianceCase.model_validate(
        dict(
            case_id=UUID(int=number),
            count_id=UUID(int=100),
            line_id=UUID(int=200 + number),
            item_id=UUID(int=300),
            item_code="DZ",
            lot_id=UUID(int=400),
            lot_code="LOT-1",
            base_unit="each",
            delta="-12",
            exposure_minor="720000",
            currency="INR",
            reasons=("quantity", "value"),
            owner_id=UUID(int=8),
            due_at=datetime(2026, 1, 10, tzinfo=UTC),
            state="open",
            counted_at=datetime(2026, 1, 6, tzinfo=UTC),
            opened_at=datetime(2026, 1, 6, tzinfo=UTC),
        )
        | change
    )


def run(numerator: int | None = 3, denominator: int | None = 4, **change: Any) -> Any:
    reason = {None: "no_roster", 0: "no_eligible_sessions"}.get(denominator)
    return MetricRun.model_validate(
        dict(
            run_id=UUID(int=1),
            week_start=date(2026, 1, 5),
            week_end=date(2026, 1, 11),
            definition_version=1,
            cutoff=CUTOFF,
            week_complete=True,
            unresolved_sessions=0,
            sources=Watermarks(roster=CUTOFF, sessions=CUTOFF, uses=None),
            values=[
                MetricValue(
                    metric=name,  # type: ignore[arg-type]
                    numerator=numerator,
                    denominator=denominator,
                    unknown_reason=reason,  # type: ignore[arg-type]
                )
                for name in (
                    "verified_coverage",
                    "unverified_capture",
                    "no_recorded_use",
                )
            ],
        )
        | change
    )


NO_BILLING = BillingFacts((), frozenset())


def review(number: int, state: str, **change: Any) -> Review:
    invoice = InvoiceView(
        source="ledger", line_ref=f"INV-{number}", revision=1,
        service_date=date(2026, 1, 6), code="HD-FIRST", amount_minor=260_000,
        currency="INR", ownership=ServiceDisposition.FIRST, received_at=CUTOFF,
    )  # fmt: skip
    return Review.model_validate(
        dict(
            session_id=UUID(int=500 + number), source_booking_id=f"BOOK-{number}",
            booked_service="HD", payer_code="PAYER", booked_date=date(2026, 1, 6),
            delivered_on=date(2026, 1, 6), ownership="FIRST", revision=1, state=state,
            reasons=("invoice_amount",) if state == "mismatch" else (), notes=(),
            due_on=date(2026, 1, 13), expected_code="HD-FIRST",
            expected_amount_minor=250_000, expected_currency="INR",
            rate_revision=UUID(int=9), invoice=invoice if state == "mismatch" else None,
            compared_at=CUTOFF,
        )
        | change
    )  # fmt: skip


def test_billing_counts_the_week_and_lists_what_needs_review() -> None:
    old = dict(booked_date=date(2025, 12, 30), delivered_on=date(2025, 12, 30))
    reviews = (
        review(1, "matched"),
        review(2, "mismatch"),
        review(3, "pending"),
        review(4, "overdue", **old, due_on=date(2026, 1, 6)),
        # Delivered in the week, although it was booked for the one before.
        review(5, "matched", booked_date=date(2026, 1, 4)),
        # Never delivered, so the booked day decides.
        review(6, "mismatch", delivered_on=None, reasons=("not_delivered",)),
        review(7, "matched", **old),
        # Compared before the care, which ended since. Then it was not compared.
        review(8, "unavailable", delivered_on=None, reasons=("not_finished",)),
    )
    missing = frozenset({UUID(int=508), UUID(int=600)})
    found = build("S", "UTC", run(), [], BillingFacts(reviews, missing)).billing
    assert found.week.model_dump() == dict(
        matched=2, pending=1, overdue=0, mismatch=2, unavailable=0
    )
    assert (found.outstanding, found.not_compared) == (4, 2)
    assert [i.source_booking_id for i in found.items] == [
        "BOOK-2",
        "BOOK-4",
        "BOOK-6",
        "BOOK-8",
    ]
    assert found.last_compared == CUTOFF


def test_billing_is_written_out_with_amounts_and_unknowns() -> None:
    reviews = (
        review(1, "matched"),
        review(2, "mismatch"),
        review(3, "overdue", expected_amount_minor=None, expected_currency=None),
        review(4, "mismatch", delivered_on=None, reasons=("not_delivered",)),
    )
    shown = text(
        build("S", "UTC", run(), [], BillingFacts(reviews, frozenset({UUID(int=600)})))
    )
    for expected in (
        "Billing for sessions in this week",
        "Matched: 1",
        "Different from the delivered session: 2",
        "Invoice overdue: 1",
        "1 delivered session has not been compared yet.",
        "Booking BOOK-2, delivered 6 January 2026. Different: invoice amount.",
        "Expected INR 2,500.00. Invoiced INR 2,600.00.",
        "Booking BOOK-3, delivered 6 January 2026. Invoice was due 13 January 2026.",
        "Expected amount unknown. No invoice.",
        "booked for 6 January 2026. Different: billed but not delivered.",
        "No charge expected. Invoiced INR 2,600.00.",
        "Billing comparisons: 12 January 2026, 03:30 (UTC)",
    ):
        assert expected in shown, expected
    empty = text(build("S", "UTC", run(), [], NO_BILLING))
    assert "No billing comparison was recorded" in empty and "Matched:" not in empty


def text(summary: Summary) -> str:
    return "\n".join(line.text for line in describe(summary))


def test_totals_never_mix_currencies_and_unknown_costs_are_counted() -> None:
    cases = [
        case(1),
        case(2, exposure_minor="5", currency="USD"),
        case(3, exposure_minor="0.5"),
        case(4, exposure_minor=None, currency=None),
    ]
    assert exposures(cases) == (
        Exposure(currency="INR", minor="720000.5"),
        Exposure(currency="USD", minor="5"),
    )
    # As many digits as a count and its cost can have.
    most = "99999999999998999900000000000001"
    assert exposures([case(1, exposure_minor=most)])[0].minor == most
    large = build("S", "UTC", run(), [case(1, exposure_minor=most)], NO_BILLING)
    assert "INR 999,999,999,999,989,999,000,000,000,000.01" in text(large)
    found = build("SITE-1", "Asia/Kolkata", run(), cases, NO_BILLING)
    assert (found.outstanding, found.opened_in_week, found.past_due) == (4, 4, 4)
    assert found.without_cost == 1


@pytest.mark.parametrize(
    ("counted", "due", "opened", "late"),
    [
        # The site is five and a half hours ahead of UTC.
        (datetime(2026, 1, 4, 18, 30, tzinfo=UTC), CUTOFF, 1, 0),
        (datetime(2026, 1, 4, 18, 29, tzinfo=UTC), CUTOFF, 0, 0),
        (datetime(2026, 1, 11, 18, 30, tzinfo=UTC), datetime(2026, 1, 12, 3, 29, tzinfo=UTC), 0, 1),
    ],
)  # fmt: skip
def test_the_week_follows_the_site_and_due_is_not_yet_late(
    counted: datetime, due: datetime, opened: int, late: int
) -> None:
    found = build(
        "SITE-1",
        "Asia/Kolkata",
        run(),
        [case(1, counted_at=counted, due_at=due)],
        NO_BILLING,
    )
    assert (found.opened_in_week, found.past_due) == (opened, late)


def test_the_report_names_sources_owner_and_due_date() -> None:
    shown = text(build("SITE-1", "Asia/Kolkata", run(), [case(1)], NO_BILLING))
    for expected in (
        "SITE-1",
        "5 January 2026 to 11 January 2026",
        "12 January 2026, 09:00 (Asia/Kolkata)",
        str(UUID(int=1)),
        "3 of 4 (75.0%)",
        "Uses: nothing recorded",
        "-12 each",
        "INR 7,200.00",
        f"Owner {UUID(int=8)}",
        "due 10 January 2026",
        "Past due",
        f"Case {UUID(int=1)}",
    ):
        assert expected in shown, expected
    yen = text(
        build(
            "S", "UTC", run(), [case(1, currency="JPY", exposure_minor="7")], NO_BILLING
        )
    )
    assert "JPY 7 in its smallest unit" in yen
    assert "saving" not in shown.lower() and "loss" not in shown.lower()


def test_unknown_is_written_out_and_never_as_zero_or_a_percentage() -> None:
    missing = text(build("S", "UTC", run(None, None), [], NO_BILLING))
    assert "Unknown. No roster" in missing and "%" not in missing
    empty = text(build("S", "UTC", run(0, 0), [], NO_BILLING))
    assert "No delivered sessions" in empty and "%" not in empty
    partial = run(week_complete=False, unresolved_sessions=2)
    shown = text(build("S", "UTC", partial, [case(1, exposure_minor=None)], NO_BILLING))
    assert "The week was not over" in shown
    assert "2 sessions have no recorded outcome" in shown
    assert "Exposure unknown" in shown


def test_the_digest_covers_every_fact() -> None:
    one = build("S", "UTC", run(), [case(1)], NO_BILLING)
    assert digest(one) == digest(build("S", "UTC", run(), [case(1)], NO_BILLING))
    for other in (
        build("T", "UTC", run(), [case(1)], NO_BILLING),
        build("S", "UTC", run(2), [case(1)], NO_BILLING),
        build("S", "UTC", run(), [case(1, delta="-11")], NO_BILLING),
    ):
        assert digest(one) != digest(other)
    assert digest(one) in text(one)


def test_only_managers_read_summaries() -> None:
    roles = FixedRoles()
    assert roles.permits("manager", "summary.read")
    # The summary shows billing results. The billing pages stay closed.
    for action in ("finance.review.read", "finance.compare", "finance.invoice.import"):
        assert not roles.permits("manager", action)
    assert not roles.permits("capture", "summary.read")
    assert not roles.permits("billing", "summary.read")


def test_published_contract_describes_both_routes() -> None:
    document = json.loads(Path("contracts/openapi.json").read_text(encoding="utf-8"))
    assert document["x-contract-versions"]["summaries"] == "1.1.0"
    base = "/api/v1/summaries/{run_id}"
    routes = {p: set(i) for p, i in document["paths"].items() if "summaries" in p}
    assert routes == {base: {"get"}, base + "/pdf": {"get"}}
    success = document["paths"][base + "/pdf"]["get"]["responses"]["200"]
    assert list(success["content"]) == ["application/pdf"]
