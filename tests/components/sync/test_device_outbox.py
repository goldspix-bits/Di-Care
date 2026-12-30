"""What a device recorded stays on it until the server has given a final answer."""

import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from devices.hold import store as v1
from devices.hold.link import Link
from devices.hold.store import Meter, Policy, Store, StoreUnavailable

ROOT = Path(__file__).parents[3]
KEY = bytes([7]) * 32
DEVICE, LOOP, METER, AVERY, BLAIR = (UUID(int=i) for i in (70, 60, 61, 1, 2))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
LIMIT = Policy("lab-1", "tds", "ppm", "50", NOW + timedelta(days=1))
BODY: dict[str, Any] = {"kind": "use", "session_id": str(LOOP), "request": {}}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "device.db"


@pytest.fixture
def store(path: Path) -> Iterator[Store]:
    with Store.create(path, KEY, DEVICE) as created:
        created.set_policy(LIMIT)
        yield created


def sequences(store: Store, person: UUID = AVERY, now: datetime = NOW) -> list[int]:
    return [event.sequence for event in store.waiting(person, now)]


def link(store: Store, answer: Callable[[httpx.Request], httpx.Response]) -> Link:
    http = httpx.Client(
        base_url="https://care.test", transport=httpx.MockTransport(answer)
    )
    return Link(store, http)


def results(*given: tuple[str, str | None]) -> Callable[..., httpx.Response]:
    """Answer the events of a request, in order, with these outcomes."""

    def answer(request: httpx.Request) -> httpx.Response:
        events = json.loads(request.content)["events"]
        rows = [
            dict(sequence=e["sequence"], event_id=e["event_id"], status=s, reason=r)
            for e, (s, r) in zip(events, given, strict=True)
        ]
        return httpx.Response(200, json={"results": rows})

    return answer


def old_file(path: Path) -> tuple[UUID, UUID]:
    """A file of version 1 with one accepted and one unsent hold."""
    path.touch()
    connection = v1._connect(path, KEY)
    connection.executescript(
        f"BEGIN; {v1._SCHEMA} INSERT INTO device VALUES (1, '{DEVICE}', 5);"
        "PRAGMA user_version = 1; COMMIT;"
    )
    first, second = uuid4(), uuid4()
    for reading in (first, second):
        connection.execute(
            """INSERT INTO reading (id, loop_id, kind, value, unit, observed_at,
                   judgement, policy_version, maximum)
               VALUES (?, ?, 'tds', '80', 'ppm', ?, 'over', 'lab-1', '50')""",
            (str(reading), str(LOOP), NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO hold (reading_id, loop_id) VALUES (?, ?)",
            (str(reading), str(LOOP)),
        )
    connection.execute(
        "UPDATE hold SET accepted_at = 'x' WHERE reading_id = ?", (str(first),)
    )
    connection.close()
    return first, second


def test_an_upgrade_keeps_the_key_the_holds_and_the_numbers(path: Path) -> None:
    first, second = old_file(path)
    for _ in range(2):
        with Store.open(path, KEY) as store:
            assert store.device_id == DEVICE
            assert store.shown_holds(LOOP) == (first,)
            (left,) = store.unpublished()
            # The old file never kept who read the meter.
            assert left.hold_id == second and left.recorded_by is None
    with Store.open(path, KEY) as store:
        assert store.next_contact() == 6
        # Two readings had the numbers 1 and 2.
        assert store.queue(AVERY, BODY).sequence == 3
        (version,) = store.connection.execute("PRAGMA user_version").fetchone()
        assert version == v1.SCHEMA_VERSION == 3
    with pytest.raises(StoreUnavailable):
        Store.open(path, bytes(32))


def test_an_interrupted_upgrade_leaves_the_old_file(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, _ = old_file(path)
    with monkeypatch.context() as patch:
        patch.setattr(v1, "_OUTBOX", v1._OUTBOX + "SELECT * FROM nothing;")
        with pytest.raises(StoreUnavailable):
            Store.open(path, KEY)
    with Store.open(path, KEY) as store:
        assert store.shown_holds(LOOP) == (first,)
        assert store.queue(AVERY, BODY).sequence == 3


def test_an_event_survives_a_crash_before_its_answer(path: Path, store: Store) -> None:
    store.close()
    script = f"""
import os
from pathlib import Path
from uuid import UUID
from devices.hold.store import Store
store = Store.open(Path({str(path)!r}), bytes([7]) * 32)
print(store.queue(UUID(int=1), {BODY!r}).event_id, flush=True)
os._exit(9)
"""
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True
    )
    assert done.returncode == 9, done.stderr
    with Store.open(path, KEY) as reopened:
        (event,) = reopened.waiting(AVERY, NOW)
        assert (event.event_id, event.body) == (UUID(done.stdout.strip()), BODY)


def test_a_reading_is_queued_with_its_judgement(store: Store) -> None:
    meter = Meter(METER, AVERY)
    store.record(LOOP, "tds", "12", "ppm", NOW, meter)
    store.record(LOOP, "tds", "12", "mS/cm", NOW, meter)
    # A reading over the limit travels as its hold, and only once.
    store.record(LOOP, "tds", "80", "ppm", NOW, meter)
    events = store.waiting(AVERY, NOW)
    assert [e.body["request"]["unit"] for e in events] == ["ppm", "mS/cm"]
    assert events[0].body["kind"] == "reading"
    assert events[0].body["request"]["meter_id"] == str(METER)
    assert len(store.unpublished()) == 1


def test_only_a_final_answer_ends_an_event(store: Store) -> None:
    for _ in range(5):
        store.queue(AVERY, BODY)
    answer = results(
        ("accepted", None),
        ("contested", "serial_in_use"),
        ("quarantined", "no_cover"),
        ("conflict", "sequence_conflict"),
        ("retry", "other_person"),
    )
    link(store, answer).sync(AVERY, NOW)
    assert sequences(store) == []
    assert sequences(store, now=NOW + timedelta(hours=1)) == [5]
    # Everything that somebody has to look at stays visible.
    assert [(p.sequence, p.status, p.reason) for p in store.problems()] == [
        (2, "contested", "serial_in_use"),
        (3, "quarantined", "no_cover"),
        (4, "conflict", "sequence_conflict"),
    ]


def test_a_lost_answer_repeats_the_same_event_later(store: Store) -> None:
    event = store.queue(AVERY, BODY)
    seen: list[dict[str, Any]] = []

    def lost(request: httpx.Request) -> httpx.Response:
        seen.extend(json.loads(request.content)["events"])
        raise httpx.ReadTimeout("lost")

    now = NOW
    waits = []
    for _ in range(12):
        link(store, lost).sync(AVERY, now)
        before = now
        while not store.waiting(AVERY, now):
            now += timedelta(seconds=1)
        waits.append((now - before).total_seconds())
    assert waits[:3] == [2, 4, 8] and max(waits) == waits[-1] == 300
    link(store, results(("accepted", None))).sync(AVERY, now)
    assert store.waiting(AVERY, now + timedelta(days=1)) == ()
    assert {e["event_id"] for e in seen} == {str(event.event_id)}
    assert {e["sequence"] for e in seen} == {event.sequence}


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(401),
        httpx.Response(503),
        httpx.Response(200, text="no json"),
        httpx.Response(200, json={"results": []}),
        httpx.Response(200, json=[]),
        httpx.Response(
            200,
            json={
                "results": [
                    dict(sequence=1, event_id=str(LOOP), status="accepted", reason=None)
                ]
            },
        ),
        httpx.Response(
            200, json={"results": [dict(sequence=1, status="accepted", reason=None)]}
        ),
    ],
)
def test_an_unclear_answer_settles_nothing(
    store: Store, answer: httpx.Response
) -> None:
    store.queue(AVERY, BODY)
    link(store, lambda _: answer).sync(AVERY, NOW)
    assert sequences(store, now=NOW + timedelta(hours=1)) == [1]
    assert store.problems() == ()


def test_one_impossible_event_does_not_block_the_others(store: Store) -> None:
    for _ in range(3):
        store.queue(AVERY, BODY)

    def answer(request: httpx.Request) -> httpx.Response:
        events = json.loads(request.content)["events"]
        if any(e["sequence"] == 2 for e in events):
            return httpx.Response(422, json={"detail": []})
        return results(*[("accepted", None)] * len(events))(request)

    link(store, answer).sync(AVERY, NOW)
    assert sequences(store, now=NOW + timedelta(hours=1)) == []
    assert [(p.sequence, p.status) for p in store.problems()] == [(2, "rejected")]


def test_each_person_sends_only_their_own_work(store: Store) -> None:
    store.queue(AVERY, BODY)
    store.queue(BLAIR, BODY)
    link(store, results(("accepted", None))).sync(BLAIR, NOW)
    assert sequences(store, AVERY) == [1] and sequences(store, BLAIR) == []


def test_a_long_outage_is_sent_in_batches(store: Store) -> None:
    for _ in range(120):
        store.queue(AVERY, BODY)
    sizes = []

    def answer(request: httpx.Request) -> httpx.Response:
        sizes.append(len(json.loads(request.content)["events"]))
        return results(*[("accepted", None)] * sizes[-1])(request)

    link(store, answer).sync(AVERY, NOW)
    assert sizes == [50, 50, 20]


def test_nothing_in_the_file_can_rewrite_an_event(store: Store) -> None:
    store.queue(AVERY, BODY)
    link(store, results(("quarantined", "no_cover"))).sync(AVERY, NOW)
    store.queue(AVERY, BODY)
    for statement in (
        "DELETE FROM outbox",
        "UPDATE outbox SET body = '{}' WHERE sequence = 2",
        "UPDATE outbox SET event_id = 'x' WHERE sequence = 2",
        "UPDATE outbox SET status = 'accepted' WHERE sequence = 1",
    ):
        with pytest.raises(Exception, match="cannot"):
            store.connection.execute(statement)
