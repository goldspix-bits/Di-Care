"""The route gives a kept answer as it is, and still asks who is reading."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, FixedRoles
from app.network import prepared
from app.network.prepared import Shared
from app.network.routes import network_router
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import PRIMARY

BINDING = Binding(subject="synthetic", role="headoffice", scope=PRIMARY)


def test_a_prepared_page_is_the_kept_answer_and_never_stored() -> None:
    calls: list[str] = []

    def reader(_: Request) -> tuple[str, Binding]:
        calls.append("read")
        return "synthetic", BINDING

    app = FastAPI()
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    app.include_router(network_router(access, reader, "prepared"))
    asked: list[Any] = []

    def kept(self: Shared, *given: Any) -> bytes:
        asked.append(given)
        return b'{"kept":true}'

    with patch.object(Shared, "read", kept):
        answer = TestClient(app).get("/api/v1/network/care")
    assert (answer.status_code, answer.json()) == (200, {"kept": True})
    assert answer.headers["content-type"] == "application/json"
    assert answer.headers["cache-control"] == "no-store"
    assert asked == [(access, "synthetic", BINDING, "care")]
    # Once before the work and once after it.
    assert calls == ["read"] * 2


def test_an_answer_without_a_lost_centre_is_not_kept_for_those_who_have_it() -> None:
    """The right to one centre can end between the two questions of one request."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    both = [
        SimpleNamespace(site_id=n, entity_id=None, day=1, current=True) for n in (1, 2)
    ]
    asked = iter([both, both[:1], both[:1]] + [both] * 3)

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        return SimpleNamespace(today=date(2026, 12, 29)), dict.fromkeys(
            given[3], next(asked)
        )

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        return SimpleNamespace(model_dump_json=lambda: str(len(rows)))

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        assert shared.read(access, "one", BINDING, "care") == b"1"
        assert shared.read(access, "two", BINDING, "care") == b"2"


def test_an_answer_ends_when_the_day_ends_at_any_of_its_centres() -> None:
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    east = SimpleNamespace(site_id=2, entity_id=None, day=1, current=True)
    made: list[int] = []

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        return SimpleNamespace(today=date(2026, 12, 29)), dict.fromkeys(
            given[3], [here, east]
        )

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        made.append(sum(row.current for row in rows))
        return SimpleNamespace(model_dump_json=lambda: str(made[-1]))

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        answers = [shared.read(access, "synthetic", BINDING, "supply") for _ in "12"]
        # Midnight at the other centre only, within the same minute.
        east.current = False
        answers.append(shared.read(access, "synthetic", BINDING, "supply"))
    assert answers == [b"2", b"2", b"1"]


def test_a_new_day_at_another_centre_gives_a_new_answer_and_loses_no_centre() -> None:
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    old, new = date(2026, 12, 29), date(2026, 12, 30)

    def centres(day: date, current: bool = True) -> list[Any]:
        here = SimpleNamespace(site_id=1, entity_id=None, day=old, current=True)
        east = SimpleNamespace(site_id=2, entity_id=None, day=day, current=current)
        return [here, east]

    # Its figures were made again before anybody asked. Then midnight comes between the
    # two questions of one request.
    asked = iter(
        [centres(old)] * 3
        + [centres(new)] * 3
        + [centres(old), centres(old, False), centres(old, False)]
    )

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        return SimpleNamespace(today=old), dict.fromkeys(given[3], next(asked))

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        said = ",".join(f"{row.day.day}{'' if row.current else '?'}" for row in rows)
        return SimpleNamespace(model_dump_json=lambda: said)

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()

        def read() -> bytes:
            return shared.read(access, "synthetic", BINDING, "supply")

        assert (read(), read()) == (b"29,29", b"29,30")
        shared._kept.clear()
        assert read() == b"29,29?"


def test_the_four_pages_come_from_one_moment() -> None:
    """The job can make new figures between the requests of one page."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    reads: list[tuple[str, ...]] = []

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        if bodies:
            reads.append(tuple(given[3]))
        return SimpleNamespace(today=date(2026, 12, 29)), dict.fromkeys(
            given[3], [here]
        )

    def combined(page: Any, clock: Any, rows: list[Any]) -> Any:
        return SimpleNamespace(model_dump_json=lambda: f"{page} {len(reads)}")

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        found = [
            shared.read(access, "synthetic", BINDING, page) for page in prepared.PAGES
        ]
    assert found == [f"{page} 1".encode() for page in prepared.PAGES]
    assert reads == [tuple(prepared.PAGES)]


@pytest.mark.parametrize("other", ["midnight", "lost"])
def test_pages_that_do_not_fit_together_are_never_shown(other: str) -> None:
    """Midnight or the end of a right can come between two of the four queries."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    east = SimpleNamespace(site_id=2, entity_id=None, day=1, current=True)
    late = SimpleNamespace(site_id=2, entity_id=None, day=1, current=False)
    then = [here] if other == "lost" else [here, late]
    reads: list[str] = []

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        found = dict.fromkeys(given[3], then if reads else [here, east])
        if bodies:
            if not reads:
                found["money"] = found["supply"] = then
            reads.append(given[1])
        return SimpleNamespace(today=date(2026, 12, 29)), found

    def combined(page: Any, clock: Any, rows: list[Any]) -> Any:
        said = "".join("y" if row.current else "n" for row in rows)
        return SimpleNamespace(model_dump_json=lambda: said)

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        # The first page was read before the end, and still shows nothing from then.
        answer = Shared().read(access, "one", BINDING, "network")
    assert answer == (b"y" if other == "lost" else b"yn")
    assert reads == ["one"] * 2


def test_a_right_that_ends_while_the_answer_is_made_counts() -> None:
    """With many centres, that takes seconds."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    east = SimpleNamespace(site_id=2, entity_id=None, day=1, current=True)
    seen = [here, east]

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        return SimpleNamespace(today=date(2026, 12, 29)), dict.fromkeys(
            given[3], list(seen)
        )

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        said = str(len(rows))
        seen[:] = [here]
        return SimpleNamespace(model_dump_json=lambda: said)

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        assert shared.read(access, "one", BINDING, "network") == b"1"
    ((_, answers),) = shared._kept.values()
    assert set(answers.values()) == {b"1"}


def test_no_page_is_shown_while_access_does_not_settle() -> None:
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    east = SimpleNamespace(site_id=2, entity_id=None, day=1, current=True)
    settled = False

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        found = dict.fromkeys(given[3], [here, east])
        if bodies and not settled:
            found["money"] = [here]
        return SimpleNamespace(today=date(2026, 12, 29)), found

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        return SimpleNamespace(model_dump_json=lambda: str(len(rows)))

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
    ):
        shared = Shared()
        with pytest.raises(Refused) as refused:
            shared.read(access, "one", BINDING, "network")
        assert (refused.value.status, refused.value.retry) == (503, "later")
        assert not shared._kept
        # It holds nobody else up.
        settled = True
        assert shared.read(access, "one", BINDING, "network") == b"2"


def test_what_changed_while_a_reader_waited_counts() -> None:
    """The right to a centre can end while somebody else makes the answer."""
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    here = SimpleNamespace(site_id=1, entity_id=None, day=1, current=True)
    east = SimpleNamespace(site_id=2, entity_id=None, day=1, current=True)
    seen = {"one": [here, east], "two": [here, east]}
    looked = Event()

    def places(*given: Any, bodies: bool) -> tuple[Any, dict[Any, list[Any]]]:
        rows = seen[given[1]]
        if given[1] == "two":
            looked.set()
        return SimpleNamespace(today=date(2026, 12, 29)), dict.fromkeys(given[3], rows)

    def combined(_: Any, clock: Any, rows: list[Any]) -> Any:
        return SimpleNamespace(model_dump_json=lambda: str(len(rows)))

    with (
        patch.object(prepared, "_places", places),
        patch.object(prepared, "_combined", combined),
        ThreadPoolExecutor(1) as pool,
    ):
        shared = Shared()
        assert shared.read(access, "one", BINDING, "care") == b"2"
        with shared._lock:
            waits = pool.submit(shared.read, access, "two", BINDING, "care")
            assert looked.wait(5)
            seen["two"] = [here]
        assert waits.result(5) == b"1"
