"""The pages of the head office from figures that a job keeps ready.

The job and the live pages use the same code for the part of one centre and for the sum.
"""

import json
from collections.abc import Iterable
from threading import Lock
from time import monotonic
from typing import Any, Literal

from sqlalchemy import text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.network import care, money, parts, rules, service, supply
from app.sessions.lifecycle import Refused

Page = Literal["network", "care", "money", "supply"]
PAGES: dict[Page, Any] = {
    "network": service,
    "care": care,
    "money": money,
    "supply": supply,
}
# Raise it when a part changes its shape or its meaning.
FORMAT = 3
# Answers for different sets of centres that stay in memory.
KEPT = 3
# How often the pages are read again when access changes between them.
TRIES = 3
_FIGURES = text(
    "SELECT * FROM public.network_figures(:page, :issuer, :subject, :bodies)"
)
_KEEP = text("""
    INSERT INTO public.network_figure AS f
        (operator_id, site_id, entity_id, page, format, day, computed_at, body)
    VALUES (:operator, :site, :entity, :page, :format, :day, :at, CAST(:body AS jsonb))
    ON CONFLICT (operator_id, site_id, entity_key, page) DO UPDATE
    SET format = excluded.format, day = excluded.day,
        computed_at = excluded.computed_at, body = excluded.body
    WHERE f.computed_at <= excluded.computed_at
""")


def make(access: Access, subject: str, binding: Binding) -> None:
    """Make every page of one centre again, under the assignment of `subject`.

    They appear together. Otherwise one page would count the centre and another not.
    """
    access.read(subject, binding, service.READ)
    scope = binding.scope
    # All of them from one moment, or two pages could contradict each other.
    while True:
        with scoped_transaction(access.engine, scope, one_moment=True) as conn:
            clock = conn.execute(service.NOW).one()
            bodies = {
                page: json.dumps(parts.store(module.part(conn, binding, clock)))
                for page, module in PAGES.items()
            }
            if conn.execute(service.NOW).one().today == clock.today:
                break
        # Midnight came between. The new day begins with what is recorded by now.
    with scoped_transaction(access.engine, scope) as conn:
        for page, body in bodies.items():
            conn.execute(
                _KEEP,
                dict(
                    operator=scope.operator_id,
                    site=scope.site_id,
                    entity=scope.entity_id,
                    page=page,
                    format=FORMAT,
                    day=clock.today,
                    at=clock.now,
                    body=body,
                ),
            )


def _places(
    access: Access, subject: str, binding: Binding, pages: Iterable[Page], bodies: bool
) -> tuple[Any, dict[Page, list[Any]]]:
    """Each centre needs its own valid assignment at this moment."""
    access.read(subject, binding, service.READ)
    allowed = {
        one.scope.assignment_id
        for one in access.allowed(
            [
                one
                for one in access.held(subject)
                if one.scope.operator_id == binding.scope.operator_id
            ],
            service.READ,
        )
    }
    given = dict(issuer=access.issuer, subject=subject, bodies=bodies)
    with scoped_transaction(access.engine, binding.scope, one_moment=True) as conn:
        clock = conn.execute(service.NOW).one()
        found = {
            page: [
                row
                for row in conn.execute(_FIGURES, given | {"page": page})
                if row.assignment_id in allowed
            ]
            for page in pages
        }
    return clock, found


def _combined(page: Page, clock: Any, rows: list[Any]) -> Any:
    """A centre without figures of its own today is not shown. The page counts it."""
    periods = rules.weeks(clock.today), rules.months(clock.today)
    ready = [
        row
        for row in rows
        # What is usable or overdue can be different since midnight.
        if row.format == FORMAT
        and row.current
        and (rules.weeks(row.day), rules.months(row.day)) == periods
    ]
    module = PAGES[page]
    found = module.combine([parts.load(module.Part, row.body) for row in ready], clock)
    return found.model_copy(
        update={
            "oldest_at": min((row.computed_at for row in ready), default=None),
            "waiting": len(rows) - len(ready),
        }
    )


def _place(row: Any) -> tuple[Any, ...]:
    return row.site_id, row.entity_id


def read(access: Access, subject: str, binding: Binding, page: Page) -> Any:
    clock, found = _places(access, subject, binding, [page], bodies=True)
    return _combined(page, clock, found[page])


class Shared:
    """One answer for everybody who may see exactly the same centres, for a minute.

    With hundreds of centres, adding them up takes seconds. Whoever asks meanwhile
    waits for that one answer. Who may see what is still asked for each person. The
    four pages are made together, because the browser joins them.
    """

    def __init__(self, seconds: float = 60) -> None:
        self._seconds = seconds
        self._lock = Lock()
        self._kept: dict[Any, tuple[float, dict[Page, bytes]]] = {}

    def read(self, access: Access, subject: str, binding: Binding, page: Page) -> bytes:
        def kept_as(clock: Any, rows: list[Any]) -> tuple[Any, ...]:
            # Midnight comes to each centre at its own time, and then its figures change.
            of = frozenset((*_place(row), row.day, row.current) for row in rows)
            return binding.scope.operator_id, clock.today, of

        # The pages of one centre are always stored together, so one tells enough.
        def look() -> tuple[Any, dict[Page, list[Any]]]:
            return _places(access, subject, binding, ["network"], bodies=False)

        clock, found = look()
        if not self._lock.acquire(blocking=False):
            self._lock.acquire()
            try:
                # A right or a day can have ended while this reader waited.
                clock, found = look()
            except BaseException:
                self._lock.release()
                raise
        try:
            kept = self._kept.get(kept_as(clock, found["network"]))
            if kept and kept[0] >= monotonic():
                return kept[1][page]
            for _ in range(TRIES):
                clock, found = _places(access, subject, binding, PAGES, bodies=True)
                states = {kept_as(clock, rows) for rows in found.values()}
                if len(states) > 1:
                    # A right or a day ended between two of the pages. An earlier one
                    # can still count a centre that this reader may not see any more.
                    continue
                answers: dict[Page, bytes] = {
                    name: _combined(name, clock, rows).model_dump_json().encode()
                    for name, rows in found.items()
                }
                # That can take seconds, and a right can have ended meanwhile.
                clock, now = look()
                if states != {kept_as(clock, now["network"])}:
                    continue
                self._kept[states.pop()] = monotonic() + self._seconds, answers
                # A few groups of readers. The oldest answers go first.
                for old in list(self._kept)[:-KEPT]:
                    del self._kept[old]
                return answers[page]
            raise Refused(503, "access_changing", retry="later")
        finally:
            self._lock.release()
