"""The answer about stock differences, for amounts that a count can really give."""

from datetime import UTC, date, datetime
from types import SimpleNamespace as Row
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.assist.questions import service

WEEK = date(2026, 12, 21)
NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("amounts", "head"),
    [
        # Half a unit at an odd price.
        (
            {"A": ["-50.5", "100"], "B": []},
            "A has the largest open difference: INR 1.50",
        ),
        # Something that costs nothing, and a centre before it without any amount.
        ({"A": [None], "B": ["0"]}, "A has the largest open difference: INR 0.00"),
    ],
)
def test_the_largest_difference_is_named(
    amounts: dict[str, list[str | None]], head: str
) -> None:
    operator = uuid4()
    held = [
        Row(name=name, scope=Row(operator_id=operator, site_id=uuid4(), entity_id=None))
        for name in amounts
    ]
    access: Any = Row(held=lambda _: held, read=lambda _, one, __: one.name)

    def cases(_: Any, __: str, one: Any, *___: Any) -> Any:
        found = [
            Row(counted_at=NOW, exposure_minor=worth, currency=worth and "INR")
            for worth in amounts[one.name]
        ]
        return Row(cases=found, next_cursor=None)

    with (
        patch.object(service, "read_cases", cases),
        patch.object(service, "_today", lambda *_: (WEEK, NOW, "UTC")),
    ):
        answer = service._stock(access, "me", held[0], "model", WEEK, NOW)  # type: ignore[arg-type]
    assert answer.text.startswith(head), answer.text
