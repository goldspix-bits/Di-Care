from typing import Any

import pytest

from app.assist.briefing.facts import Fact, NotTrue, check
from app.assist.gateway import StandIn, Unreadable
from app.assist.questions.service import understood

FACTS = (
    Fact("F1", "Sessions: 2 of 4, 50.0%.", "verified_coverage", "a week", True),
    Fact("F2", "Loops on hold: 1.", "queue", "now", True),
)


def one(text: str, facts: Any = ("F1",), hypothesis: Any = False) -> list[Any]:
    return [{"text": text, "facts": list(facts), "hypothesis": hypothesis}]


def test_a_sentence_holds_only_the_figures_of_its_facts() -> None:
    found = check(one("Half of them, 2 of 4 (50.0%), were scanned."), FACTS)
    assert found[0].facts == ("F1",)
    assert check(one("It may be because of 1 loop.", ("F2",), True), FACTS)


@pytest.mark.parametrize(
    "answer",
    [
        one("3 of 4 were scanned."),
        # A true number, but of another fact.
        one("1 loop is on hold."),
        one("It fell because of the pump."),
        one("This was caused by staff."),
        one("Nothing."[:0]),
        one("Fine.", ()),
        one("Fine.", ("F9",)),
        one("Fine.", hypothesis="no"),
        one("Line\nbreak"),
        [{"text": "Fine.", "facts": ["F1"], "hypothesis": False, "act": "release"}],
        one("Fine.") * 9,
        [],
        "Fine.",
        None,
    ],
)
def test_a_text_that_says_more_is_refused(answer: object) -> None:
    with pytest.raises(NotTrue):
        check(answer, FACTS)


@pytest.mark.parametrize(
    ("words", "topic", "period"),
    [
        ("Which site had the largest stock discrepancy last week?",
         "stock_difference", "last_week"),
        ("Where did scan coverage fall in the week before last?",
         "scan_coverage", "week_before_last"),
        ("What is at risk next shift?", "next_shift", None),
        ("Which services need review?", "billing_review", None),
    ],
)  # fmt: skip
def test_the_stand_in_knows_four_questions(
    words: str, topic: str, period: str | None
) -> None:
    assert understood(StandIn().understand(words)) == (topic, period)


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "stock_difference",
        {"topic": "patients", "period": None},
        {"topic": "next_shift", "period": "SELECT 1"},
        {"topic": "next_shift", "period": None, "site": "all"},
    ],
)
def test_an_answer_of_another_form_is_no_topic(answer: object) -> None:
    with pytest.raises(Unreadable):
        understood(answer)
    with pytest.raises(Unreadable):
        StandIn().understand("How many patients are ill?")
