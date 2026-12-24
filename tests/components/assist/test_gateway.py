from typing import Any

import pytest

from app.assist.gateway import (
    FIELDS,
    Kind,
    Off,
    StandIn,
    Unavailable,
    Unreadable,
    dot,
    hide,
    propose,
)


class Says(Off):
    model = "test"

    def __init__(self, answer: object) -> None:
        self.answer = answer

    def read(self, kind: Kind, content: bytes) -> object:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_the_stand_in_reads_only_made_up_pictures() -> None:
    picture = hide(dot(), "label", {"serial": {"value": "SYN-1", "confidence": 0.9}})
    found = propose(StandIn(), "label", picture)["serial"]
    assert (found.value, found.confidence) == ("SYN-1", 0.9)
    for content, kind in (
        (dot(), "label"),
        (b"\xff\xd8\xff a real photo", "label"),
        # A picture of a label is no meter.
        (picture, "meter"),
        (picture[:60], "label"),
    ):
        with pytest.raises(Unreadable):
            propose(StandIn(), kind, content)  # type: ignore[arg-type]
    with pytest.raises(Unavailable):
        propose(StandIn(), "label", hide(dot(), "label", {}, outage=True))
    with pytest.raises(Unavailable):
        propose(Off(), "label", picture)


def test_a_missing_value_is_no_zero() -> None:
    found = propose(Says({"amount": "0", "supplier": None}), "receipt", b"")
    assert found["amount"].value == "0"
    assert found["supplier"].value is None
    assert tuple(found) == FIELDS["receipt"]


@pytest.mark.parametrize(
    "answer",
    [
        "SYN-1",
        {"serial": "A", "release_loop": "yes"},
        {"serial": 5},
        {"serial": "A" * 201},
        {"serial": "A\nB"},
        {"serial": ""},
        {"serial": None},
        {},
        {"serial": {"value": "A", "confidence": 7}},
    ],
)
def test_an_answer_of_another_form_is_not_used(answer: Any) -> None:
    with pytest.raises(Unreadable):
        propose(Says(answer), "label", b"")


def test_a_failing_service_is_an_outage() -> None:
    with pytest.raises(Unavailable):
        propose(Says(TimeoutError()), "label", b"")
