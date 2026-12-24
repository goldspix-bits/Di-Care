import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.identity.access import FixedRoles
from app.reporting.metrics.contracts import RunRequest
from app.reporting.metrics.rules import (
    Session,
    Value,
    counted,
    is_unresolved,
    monday,
    summarise,
)

MONDAY = date(2026, 1, 5)


def values(*captures: tuple[str, ...], roster: bool = True) -> dict[str, Value]:
    sessions = [Session(str(i), used) for i, used in enumerate(captures)]
    return {v.metric: v for v in summarise(sessions, roster=roster)}


@pytest.mark.parametrize(
    ("captures", "metric"),
    [
        (("barcode",), "verified_coverage"),
        (("barcode", "barcode"), "verified_coverage"),
        (("manual",), "unverified_capture"),
        (("barcode", "manual"), "unverified_capture"),
        ((), "no_recorded_use"),
    ],
)
def test_each_session_counts_in_exactly_one_metric(
    captures: tuple[str, ...], metric: str
) -> None:
    found = values(captures)
    assert {name for name, v in found.items() if v.numerator} == {metric}
    assert {v.denominator for v in found.values()} == {1}
    assert [m for m in found if counted(m, captures)] == [metric]


def test_a_replacement_that_was_not_scanned_is_not_verified() -> None:
    found = values(("barcode",), ("barcode", "manual"), ("manual",), ())
    coverage = found["verified_coverage"]
    assert (coverage.numerator, coverage.denominator) == (1, 4)
    assert sum(v.numerator or 0 for v in found.values()) == 4


def test_a_repeated_session_is_counted_once_and_a_conflict_is_refused() -> None:
    twice = [Session("a", ("barcode",)), Session("a", ("barcode",))]
    first = summarise(twice, roster=True)[0]
    assert (first.numerator, first.denominator) == (1, 1)
    with pytest.raises(ValueError, match="conflict"):
        summarise([Session("a", ("barcode",)), Session("a", ())], roster=True)


def test_no_delivery_and_no_roster_are_different_unknowns() -> None:
    for value in values().values():
        assert (value.numerator, value.denominator) == (0, 0)
        assert value.unknown_reason == "no_eligible_sessions"
    for value in values(roster=False).values():
        assert (value.numerator, value.denominator) == (None, None)
        assert value.unknown_reason == "no_roster"
    assert values(("manual",))["verified_coverage"].unknown_reason is None


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 1, 5), MONDAY),
        (date(2026, 1, 11), MONDAY),
        (date(2026, 1, 12), date(2026, 1, 12)),
        (date(2026, 1, 1), date(2025, 12, 29)),
    ],
)
def test_weeks_run_from_monday_to_sunday(day: date, expected: date) -> None:
    assert monday(day) == expected


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"state": "started"}, True),
        ({"state": "started", "booked": date(2026, 1, 6)}, True),
        ({"state": "draft"}, True),
        # Today's booking may still start.
        ({"state": "draft", "booked": date(2026, 1, 6)}, False),
        ({"state": "completed"}, False),
        ({"state": "missed"}, False),
    ],
)
def test_a_past_booking_without_an_outcome_is_unresolved(
    change: dict[str, Any], expected: bool
) -> None:
    facts = {"state": "draft", "booked": MONDAY, "today": date(2026, 1, 6), **change}
    assert is_unresolved(**facts) is expected


def test_published_contract_describes_every_metric_route() -> None:
    document = json.loads(Path("contracts/openapi.json").read_text(encoding="utf-8"))
    assert document["x-contract-versions"]["metrics"] == "1.0.0"
    assert {
        (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
        if "metrics" in operation.get("tags", [])
    } == {
        ("post", "/api/v1/metrics/runs"),
        ("get", "/api/v1/metrics/weeks/{week_start}"),
        ("get", "/api/v1/metrics/runs/{run_id}"),
        ("get", "/api/v1/metrics/runs/{run_id}/sessions"),
    }


def test_only_managers_hold_the_metric_actions() -> None:
    roles = FixedRoles()
    for action in ("metrics.run", "metrics.read"):
        assert roles.permits("manager", action)
        assert not roles.permits("capture", action)
        assert not roles.permits("billing", action)
    for action in ("session.start", "stock.count", "finance.review.read"):
        assert not roles.permits("manager", action)


def test_a_week_must_start_on_monday() -> None:
    body = {"occurred_at": "2026-01-12T00:00:00Z", "week_start": "2026-01-05"}
    assert RunRequest.model_validate_json(json.dumps(body)).week_start == MONDAY
    with pytest.raises(ValidationError):
        RunRequest.model_validate_json(json.dumps({**body, "week_start": "2026-01-06"}))
