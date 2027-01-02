"""A week at a centre begins at midnight there, not where the question was asked."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.assist.questions import service
from app.assist.questions.contracts import Question
from app.identity.access import Binding
from app.identity.scope import Scope

WEEK = date(2026, 12, 14)
ZONES = {UUID(int=1): "UTC", UUID(int=2): "Asia/Kolkata"}


def test_each_centre_counts_its_own_week(monkeypatch: pytest.MonkeyPatch) -> None:
    places = [
        Binding(
            subject="me", role="manager",
            scope=Scope(UUID(int=9), UUID(int=8), site, None, UUID(int=7)),
        )
        for site in ZONES
    ]  # fmt: skip
    # Sunday evening in UTC, and Monday already in India.
    case = SimpleNamespace(
        counted_at=datetime(2026, 12, 13, 20, tzinfo=UTC), exposure_minor="500",
        currency="INR",
    )  # fmt: skip
    page = SimpleNamespace(cases=(case,), next_cursor=None)

    class Held:
        def held(self, subject: str) -> list[Binding]:
            return places

        def read(self, subject: str, binding: Binding, action: str) -> str:
            return f"SITE-{binding.scope.site_id.int}"

    def today(access: Any, binding: Binding) -> tuple[date, datetime, str]:
        now = datetime(2026, 12, 23, 9, tzinfo=UTC)
        return now.date(), now, ZONES[binding.scope.site_id]

    monkeypatch.setattr(service, "_today", today)
    monkeypatch.setattr(service, "read_cases", lambda *given: page)
    access: Any = Held()
    reader: Any = SimpleNamespace(
        model="none",
        understand=lambda text: {"topic": "stock_difference", "period": None},
    )
    answer = service.ask(
        access, "me", places[0], reader,
        Question(text="Which site had the largest?", week_start=WEEK),
    )  # fmt: skip
    assert [line.text for line in answer.lines] == [
        "SITE-2: 1 open, INR 5.00",
        "SITE-1: 0 open, no known value",
    ]
