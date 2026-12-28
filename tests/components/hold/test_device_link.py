"""The device believes only a complete, current answer from the server."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from devices.hold.link import Link
from devices.hold.store import Centre, Meter, Policy, Store

DEVICE, LOOP = UUID(int=70), UUID(int=60)
CENTRE = Centre(UUID(int=1), UUID(int=3), None)
PERSON = UUID(int=9)
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)


class Server:
    """Keeps holds as the real routes do. `reply` can spoil one answer."""

    def __init__(self) -> None:
        self.holds: dict[str, dict[str, Any]] = {}
        self.released: set[str] = set()
        self.contacts: list[dict[str, Any]] = []
        self.reply: Callable[[httpx.Request, httpx.Response], httpx.Response] = (
            lambda request, response: response
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        return self.reply(request, self.handle(request))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            state = "held" if set(self.holds) - self.released else "released"
            return httpx.Response(
                200,
                json={"stations": [{"loop_id": str(LOOP), "readiness": state}]},
            )
        body = json.loads(request.content)
        if request.url.path.endswith("/holds"):
            key = request.headers["idempotency-key"]
            known = key in self.holds
            assert not known or self.holds[key] == body
            self.holds[key] = body
            return httpx.Response(200 if known else 201, json={"hold_id": key})
        self.contacts.append(body)
        open_holds = set(self.holds) - self.released
        readiness = (
            "held" if open_holds else "unknown" if body["pending"] else "released"
        )
        return httpx.Response(
            200,
            json={
                "loop_id": str(LOOP),
                "readiness": readiness,
                "checked_at": NOW.isoformat(),
                "lease_until": (NOW + timedelta(seconds=30)).isoformat(),
                "released": [h for h in body["holds"] if h in self.released],
                "contact_at": f"2026-03-30T12:00:0{len(self.contacts) % 10}+00:00",
            },
        )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    path = tmp_path / "device.db"
    with Store.create(path, bytes(range(32)), DEVICE, CENTRE) as created:
        created.set_policy(Policy("lab-1", "tds", "ppm", "50", NOW + timedelta(1)))
        yield created


def link(store: Store, server: Server, clock: float = 100.0) -> Link:
    http = httpx.Client(
        transport=httpx.MockTransport(server), base_url="http://synthetic"
    )
    return Link(store, http, clock=lambda: clock)


def may_start(store: Store, device: Link) -> bool:
    return store.may_start(LOOP, device.report(LOOP), now=NOW, clock=101.0)


def test_a_complete_answer_allows_a_start_until_the_lease_ends(store: Store) -> None:
    server = Server()
    answer = link(store, server).report(LOOP)
    assert store.may_start(LOOP, answer, now=NOW, clock=129.9)
    assert not store.may_start(LOOP, answer, now=NOW, clock=130.0)
    # Only the second report can renew the lease. It names the moment of the first.
    same = {"device_id": str(DEVICE), "pending": 0, "holds": [], "proof": store.proof}
    assert server.contacts == [
        {**same, "sequence": 1},
        {**same, "sequence": 2, "last_contact": "2026-03-30T12:00:01+00:00"},
    ]


def test_a_hold_is_published_once_even_when_the_reply_is_lost(store: Store) -> None:
    server = Server()
    device = link(store, server)
    held = store.record(LOOP, "tds", "61", "ppm", NOW, recorded_by=PERSON).reading_id

    def lose(request: httpx.Request, response: httpx.Response) -> httpx.Response:
        raise httpx.ReadError("synthetic loss")

    server.reply = lose
    assert device.report(LOOP) is None
    assert store.pending(LOOP) == 1
    # The report that a hold waits is still attempted, and ends the lease.
    assert [c["pending"] for c in server.contacts] == [1]
    server.reply = lambda request, response: response
    assert not may_start(store, device)
    assert store.pending(LOOP) == 0 and list(server.holds) == [str(held)]
    assert server.holds[str(held)] == {
        "device_id": str(DEVICE),
        "observed_at": NOW.isoformat(),
        "policy_version": "lab-1",
        "kind": "tds",
        "value": "61",
        "unit": "ppm",
        "limit": "50",
        "centre": {
            "operator_id": str(CENTRE.operator_id),
            "site_id": str(CENTRE.site_id),
            "entity_id": None,
        },
        "recorded_by": str(PERSON),
    }
    assert server.contacts[-1]["holds"] == [str(held)]
    server.released.add(str(held))
    # The answer that names the release also has to say that the loop is released.
    assert may_start(store, device)


def test_a_refused_hold_stays_pending_and_ends_the_lease(store: Store) -> None:
    server = Server()
    store.record(LOOP, "tds", "61", "ppm", NOW, recorded_by=PERSON)
    server.reply = lambda request, response: (
        httpx.Response(404, json={"code": "unknown_loop"})
        if request.url.path.endswith("/holds")
        else response
    )
    assert not may_start(store, link(store, server))
    assert store.pending(LOOP) == 1 and server.contacts[-1]["pending"] == 1


def test_a_hold_saved_between_the_reports_is_counted(store: Store) -> None:
    server = Server()

    def dirty(request: httpx.Request, response: httpx.Response) -> httpx.Response:
        if len(server.contacts) == 1:
            store.record(LOOP, "tds", "61", "ppm", NOW, recorded_by=PERSON)
        return response

    server.reply = dirty
    assert not may_start(store, link(store, server))
    assert [c["pending"] for c in server.contacts] == [0, 1]


def test_a_hold_names_who_recorded_it(store: Store) -> None:
    server = Server()
    store.record(LOOP, "tds", "61", "ppm", NOW, recorded_by=PERSON)
    link(store, server).report(LOOP)
    (sent,) = server.holds.values()
    assert sent["recorded_by"] == str(PERSON)


def test_a_hold_names_both_readers_that_the_device_knows(store: Store) -> None:
    server, other = Server(), UUID(int=10)
    for reader in (PERSON, other):
        meter = Meter(UUID(int=30), reader)
        store.record(LOOP, "tds", "61", "ppm", NOW, meter, recorded_by=PERSON)
    link(store, server).report(LOOP)
    once, both = server.holds.values()
    assert once["recorded_by"] == both["recorded_by"] == str(PERSON)
    assert "also_recorded_by" not in once
    assert both["also_recorded_by"] == str(other)


def test_a_hold_without_its_reader_blocks_the_loop_until_somebody_names_them(
    store: Store,
) -> None:
    server = Server()
    held = store.record(LOOP, "tds", "61", "ppm", NOW).reading_id
    assert not may_start(store, link(store, server))
    assert server.holds == {} and server.contacts[-1]["pending"] == 1
    store.name_recorder(held, PERSON)
    link(store, server).report(LOOP)
    assert server.holds[str(held)]["recorded_by"] == str(PERSON)
    assert store.pending(LOOP) == 0
    # A name stays, and an unknown hold gets none.
    for hold in (held, UUID(int=5)):
        with pytest.raises(ValueError):
            store.name_recorder(hold, PERSON)


def test_a_device_without_a_centre_sends_no_hold(tmp_path: Path) -> None:
    server = Server()
    with Store.create(tmp_path / "new.db", bytes(range(32)), DEVICE) as store:
        store.set_policy(Policy("lab-1", "tds", "ppm", "50", NOW + timedelta(1)))
        store.record(LOOP, "tds", "61", "ppm", NOW, recorded_by=PERSON)
        assert not may_start(store, link(store, server))
        assert server.holds == {} and server.contacts[-1]["pending"] == 1
        store.bind(CENTRE)
        link(store, server).report(LOOP)
        assert len(server.holds) == 1


def test_doubt_about_another_loop_does_not_block_this_one(store: Store) -> None:
    server = Server()
    store.record(UUID(int=61), "tds", "10", "mS/cm", NOW, recorded_by=PERSON)
    assert may_start(store, link(store, server))
    assert server.contacts[-1]["pending"] == 0


def test_an_unjudged_reading_is_reported_as_pending(store: Store) -> None:
    server = Server()
    store.record(LOOP, "tds", "10", "mS/cm", NOW, recorded_by=PERSON)
    assert not may_start(store, link(store, server))
    assert server.contacts[-1]["pending"] == 1 and server.holds == {}


@pytest.mark.parametrize(
    "spoiled",
    [
        httpx.Response(500),
        httpx.Response(401, json={"code": "unauthenticated"}),
        httpx.Response(409, json={"code": "stale_contact"}),
        httpx.Response(302, headers={"location": "/"}),
        httpx.Response(200, text="released"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"readiness": "released"}),
    ],
)
def test_a_spoiled_answer_is_no_answer(store: Store, spoiled: httpx.Response) -> None:
    server = Server()
    server.reply = lambda request, response: spoiled
    device = link(store, server)
    assert device.report(LOOP) is None and device.look(LOOP) is None


def test_an_answer_about_another_loop_is_no_answer(store: Store) -> None:
    device = link(store, Server())
    assert device.report(uuid4()) is None and device.look(uuid4()) is None


def test_another_screen_reads_the_state_without_reporting(store: Store) -> None:
    server = Server()
    answer = link(store, server).look(LOOP)
    assert store.may_start(LOOP, answer, now=NOW, clock=109.0)
    assert not store.may_start(LOOP, answer, now=NOW, clock=110.0)
    assert server.contacts == []
