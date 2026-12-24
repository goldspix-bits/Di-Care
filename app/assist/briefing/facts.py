"""What a text may say about one weekly report, and the check of a drafted text.

Every figure comes from the report itself. A drafted sentence has to name the facts
it uses, and may hold no number that these facts do not hold.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.reporting.digest.contracts import Digest

MAX_SENTENCES = 8
MAX_LENGTH = 400
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Words that explain. Only a reviewed case could establish a cause.
_CAUSE = re.compile(
    r"\b(because|caus\w*|due to|owing to|result(?:s|ed)? (?:of|from|in)|reason|led to"
    r"|why|therefore|thanks to|so that)\b",
    re.IGNORECASE,
)
_NAMES = {
    "verified_coverage": "Sessions with only scanned dialyzers",
    "unverified_capture": "Sessions with a dialyzer typed in by hand",
    "no_recorded_use": "Sessions without a recorded dialyzer",
}


@dataclass(frozen=True)
class Fact:
    """`source` names the part of the report where a person can look it up."""

    id: str
    text: str
    source: str
    window: str
    fresh: bool


@dataclass(frozen=True)
class Sentence:
    text: str
    facts: tuple[str, ...]
    hypothesis: bool


class NotTrue(Exception):
    """A drafted text that does not agree with its facts."""


def _share(numerator: int, denominator: int) -> str:
    tenths = (numerator * 2000 + denominator) // (denominator * 2)
    return f"{tenths // 10}.{tenths % 10}"


def collect(digest: Digest, before: Digest | None) -> tuple[Fact, ...]:
    """`before` is the report of the week before, if the reader has one."""
    run = digest.content.summary.run
    stale = {source.kind for source in digest.content.sources if source.stale}
    week = f"{run.week_start} to {run.week_end}"
    found: list[Fact] = []

    def add(text: str, source: str, window: str, fresh: bool) -> None:
        found.append(Fact(f"F{len(found) + 1}", text, source, window, fresh))

    earlier = (
        {v.metric: v for v in before.content.summary.run.values}
        if before
        and before.content.summary.run.definition_version == run.definition_version
        else {}
    )
    fresh = not stale & {"roster", "sessions", "uses"}
    for value in run.values:
        name = _NAMES[value.metric]
        if value.numerator is None or not value.denominator:
            add(f"{name}: no figure for this week.", value.metric, week, fresh)
            continue
        text = (
            f"{name}: {value.numerator} of {value.denominator}, "
            f"{_share(value.numerator, value.denominator)}%."
        )
        old = earlier.get(value.metric)
        if old and old.numerator is not None and old.denominator:
            text += (
                f" The week before: {old.numerator} of {old.denominator}, "
                f"{_share(old.numerator, old.denominator)}%."
            )
        add(text, value.metric, week, fresh)
    summary, queue = digest.content.summary, digest.content.queue
    now = f"at {queue.as_of:%Y-%m-%d %H:%M} UTC"
    add(
        f"Stock count differences: {summary.outstanding} open, "
        f"{summary.past_due} past due, {summary.without_cost} without a known cost.",
        "cases",
        now,
        True,
    )
    billing = summary.billing.week
    add(
        f"Billing of this week: {billing.mismatch} different, {billing.overdue} "
        f"with a late invoice, {billing.unavailable} not comparable.",
        "billing",
        week,
        "billing" not in stale,
    )
    add(
        f"Water loops on hold: {len(queue.held_loops)}. "
        f"Missing readings: {len(queue.missing_readings)}.",
        "queue",
        now,
        "readings" not in stale,
    )
    add(
        f"Handover tasks: {queue.handover_tasks.open} open, "
        f"{queue.handover_tasks.past_due} past due. Follow-ups of patients: "
        f"{queue.follow_ups.open} open, {queue.follow_ups.past_due} past due.",
        "queue",
        now,
        True,
    )
    if stale:
        add(
            f"Sources that may be out of date: {', '.join(sorted(stale))}.",
            "sources",
            now,
            False,
        )
    return tuple(found)


def check(answer: object, facts: Sequence[Fact]) -> tuple[Sentence, ...]:
    """Take a drafted text only if it holds nothing but its facts."""
    known = {fact.id: fact for fact in facts}
    if not isinstance(answer, list) or not 0 < len(answer) <= MAX_SENTENCES:
        raise NotTrue
    sentences = []
    for part in answer:
        if not isinstance(part, dict) or set(part) != {"text", "facts", "hypothesis"}:
            raise NotTrue
        text: Any = part["text"]
        cited: Any = part["facts"]
        guess: Any = part["hypothesis"]
        if (
            not isinstance(text, str)
            or not 0 < len(text) <= MAX_LENGTH
            or not text.isprintable()
            or not isinstance(cited, list)
            or not cited
            or not all(isinstance(name, str) and name in known for name in cited)
            or not isinstance(guess, bool)
        ):
            raise NotTrue
        allowed = {n for name in cited for n in _NUMBER.findall(known[name].text)}
        if not set(_NUMBER.findall(text)) <= allowed:
            raise NotTrue
        if _CAUSE.search(text) and not guess:
            raise NotTrue
        sentences.append(Sentence(text, tuple(cited), guess))
    return tuple(sentences)
