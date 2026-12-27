import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.replay.billing import replay


def booking(number: str = "1", **change: Any) -> str:
    return json.dumps(
        {
            "booking_id": number,
            "site": "SITE-1",
            "date": "2026-02-10",
            "outcome": "completed",
            "payer": "SELF",
            "ownership": "operator",
            "use_number": 1,
            "invoiced_service": "FIRST",
            "invoice_due": True,
            "booked_service": "ignored",
            **change,
        }
    )


def rate(service: str = "FIRST", amount: Any = 2800, **change: Any) -> str:
    return json.dumps(
        {
            "site": "SITE-1",
            "payer": "SELF",
            "service": service,
            "amount_inr": amount,
            "valid_from": "2026-01-05",
            **change,
        }
    )


RATES = [rate(), rate("REPEAT", 2500), rate("BYO", 2300)]


def only(line: str, rates: list[str] = RATES) -> dict[str, Any]:
    (result,) = replay([line], rates)
    return result


@pytest.mark.parametrize(
    ("change", "service", "decision", "amount"),
    [
        ({}, "FIRST", "aligned", 2800),
        ({"use_number": 2, "invoiced_service": "REPEAT"}, "REPEAT", "aligned", 2500),
        ({"use_number": 2}, "REPEAT", "review", 2500),
        ({"ownership": "patient", "use_number": 3}, "BYO", "review", 2300),
        ({"invoiced_service": None}, "FIRST", "overdue", 2800),
        ({"invoiced_service": None, "invoice_due": False}, "FIRST", "pending", 2800),
    ],
)
def test_the_delivered_service_decides(
    change: dict[str, Any], service: str, decision: str, amount: int
) -> None:
    assert only(booking(**change)) == {
        "booking_id": "1",
        "service": service,
        "decision": decision,
        "illustrative_rate_inr": amount,
    }


def test_a_missing_or_ambiguous_rate_goes_to_review_without_an_amount() -> None:
    for rates in ([], [rate(valid_from="2026-03-01")], [rate(), rate(amount=1)]):
        found = only(booking(), rates)
        assert (found["decision"], found["illustrative_rate_inr"]) == ("review", None)


def test_the_latest_rate_in_force_applies() -> None:
    rates = [
        rate(amount=1),
        rate(amount=2, valid_from="2026-02-10"),
        rate(amount=3, valid_from="2026-02-11"),
    ]
    assert only(booking(), rates)["illustrative_rate_inr"] == 2


def test_only_deliveries_are_decided_and_repeats_are_counted_once() -> None:
    lines = [
        booking("2", outcome="shortened"),
        booking("1"),
        booking("1"),
        booking("3", outcome="missed", ownership=None, use_number=None),
    ]
    assert [r["booking_id"] for r in replay(lines, RATES)] == ["1", "2"]


@pytest.mark.parametrize(
    ("lines", "rates"),
    [
        ([booking(), booking(use_number=2)], RATES),
        ([booking(ownership="unknown")], RATES),
        ([booking(use_number=0)], RATES),
        ([booking(invoiced_service="OTHER")], RATES),
        ([booking(invoice_due=None)], RATES),
        ([booking()], [rate(amount=2800.5)]),
        ([booking()], ["{}"]),
        ([booking()], [rate(site=None)]),
        ([booking()], [rate(payer=" ")]),
        (["[]"], RATES),
    ],
)
def test_unclear_history_is_refused(lines: list[str], rates: list[str]) -> None:
    with pytest.raises(ValueError):
        list(replay(lines, rates))


@pytest.mark.parametrize("name", ["site", "payer"])
def test_an_unknown_place_or_payer_has_no_price(name: str) -> None:
    missing: dict[str, Any] = {name: None}
    found = only(booking(**missing))
    assert (found["decision"], found["illustrative_rate_inr"]) == ("review", None)


def test_the_command_writes_nothing_when_a_row_is_wrong(tmp_path: Path) -> None:
    prices, history = tmp_path / "rates.jsonl", tmp_path / "bookings.jsonl"
    prices.write_text("\n".join(RATES), encoding="utf-8")

    def run(text: str) -> subprocess.CompletedProcess[str]:
        history.write_text(text, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "tools.replay.billing", str(history), str(prices)],
            capture_output=True,
            text=True,
            timeout=30,
        )

    good = run(booking() + "\n")
    assert good.returncode == 0 and json.loads(good.stdout)["decision"] == "aligned"
    bad = run(booking() + "\n{\n")
    assert (bad.returncode, bad.stdout) == (1, "")
