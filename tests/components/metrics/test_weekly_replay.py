import json
import subprocess
import sys
from typing import Any

import pytest

from tools.replay.weekly import replay


def row(booking: str, **change: Any) -> str:
    return json.dumps(
        {
            "booking_id": booking,
            "site": "SITE-1",
            "date": "2026-01-05",
            "outcome": "completed",
            "capture": "barcode",
            "payer": "ignored",
            **change,
        }
    )


def test_weeks_are_keyed_by_site_and_monday() -> None:
    lines = [
        row("1"),
        row("2", outcome="shortened"),
        row("3", capture="manual", date="2026-01-11"),
        row("4", outcome="missed", capture=None),
        row("5", date="2026-01-12"),
        row("6", site="SITE-2"),
        row("7", site="SITE-2", capture="ocr_confirmed"),
        row("1"),
        "",
    ]
    assert list(replay(lines)) == [
        {"site": "SITE-1", "week_of": "2026-01-05", "eligible": 3, "verified": 2},
        {"site": "SITE-1", "week_of": "2026-01-12", "eligible": 1, "verified": 1},
        {"site": "SITE-2", "week_of": "2026-01-05", "eligible": 2, "verified": 1},
    ]


def test_a_partly_scanned_replacement_and_an_empty_week_are_kept() -> None:
    lines = [
        row("1", capture=["barcode", "manual"]),
        row("2", outcome="cancelled", capture=None, date="2026-01-12"),
    ]
    assert [(r["eligible"], r["verified"]) for r in replay(lines)] == [(1, 0), (0, 0)]


@pytest.mark.parametrize(
    "lines",
    [
        [row("1"), row("1", capture="manual")],
        [row("1"), row("1", date="2026-01-12")],
        [row("1", capture="ocr-guess")],
        [row("1", outcome="unknown")],
        [row("1", date="soon")],
        ['{"booking_id": "1"}'],
        ["[]"],
        ["{"],
    ],
)
def test_unclear_input_is_refused(lines: list[str]) -> None:
    with pytest.raises(ValueError):
        list(replay(lines))


def test_two_centres_can_use_the_same_booking_number() -> None:
    lines = [row("1"), row("1", site="SITE-2", capture="manual")]
    assert [(w["site"], w["eligible"], w["verified"]) for w in replay(lines)] == [
        ("SITE-1", 1, 1),
        ("SITE-2", 1, 0),
    ]


def test_the_command_writes_nothing_when_a_row_is_wrong() -> None:
    def run(text: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tools.replay.weekly"],
            input=text,
            capture_output=True,
            text=True,
            timeout=30,
        )

    good = run(row("1") + "\n")
    assert good.returncode == 0
    assert json.loads(good.stdout)["verified"] == 1
    bad = run(row("1") + "\n{\n")
    assert (bad.returncode, bad.stdout) == (1, "")
