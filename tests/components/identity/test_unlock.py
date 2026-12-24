"""The short code that opens a session again on one shared tablet."""

from collections.abc import Iterator
from contextlib import contextmanager
from time import time
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding, PolicyUnavailable, Selection
from app.identity.oidc import Identity, InvalidLogin, Provider, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.seats import MEMBERS, SHIFT, TRIES, Seats, too_simple

CODE, OTHER = "271828", "314159"
TABLET, SECOND = UUID(int=70), UUID(int=71)
SCOPE = Scope(UUID(int=1), UUID(int=2), UUID(int=3), None, UUID(int=4))
PLACE = Selection(operator_id=UUID(int=1), site_id=UUID(int=3), entity_id=None)
SETTINGS = Settings(
    issuer="https://id.example",
    client_id="client",
    origin="https://app.example",
    bindings=tuple(
        Binding(subject=name, role="capture", scope=SCOPE) for name in ("asha", "bela")
    ),
)


def add(seats: Seats, subject: str, token: str = "", **changes: Any) -> str:
    given: dict[str, Any] = dict(
        device_id=TABLET, identity=Identity(subject, time() + 900), selection=PLACE,
        scope=SCOPE, name=subject.title(), code=CODE,
    )  # fmt: skip
    return seats.add(token, **{**given, **changes})


def person(seats: Seats, token: str, name: str) -> str:
    return next(k for k, shown in seats.people(token).items() if shown == name)


@pytest.mark.parametrize("code", ["000000", "123456", "987654"])
def test_codes_that_everybody_tries_are_too_simple(code: str) -> None:
    assert too_simple(code)
    assert not too_simple(CODE)


def test_a_code_works_on_its_own_tablet_only() -> None:
    seats = Seats()
    here = add(seats, "asha")
    assert add(seats, "bela", here) == here
    there = add(seats, "asha", here, device_id=SECOND, code=OTHER)
    assert there != here
    asha = person(seats, here, "Asha")
    assert seats.open(here, asha, CODE)[0].identity.subject == "asha"
    with pytest.raises(InvalidLogin):
        seats.open(there, asha, CODE)
    assert seats.people("unknown") == {}


def test_the_fifth_wrong_code_removes_it() -> None:
    seats = Seats()
    token = add(seats, "asha")
    asha = person(seats, token, "Asha")
    for _ in range(TRIES - 1):
        with pytest.raises(InvalidLogin):
            seats.open(token, asha, OTHER)
    # A right one starts the count again.
    seats.open(token, asha, CODE)
    for _ in range(TRIES):
        with pytest.raises(InvalidLogin):
            seats.open(token, asha, OTHER)
    with pytest.raises(InvalidLogin):
        seats.open(token, asha, CODE)
    assert seats.people(token) == {}


def test_a_code_ends_with_the_shift_and_never_renews_itself() -> None:
    seats = Seats()
    old = Identity("asha", time() + 900, signed_in=time() - SHIFT + 60)
    token = add(seats, "asha", identity=old)
    asha = person(seats, token, "Asha")
    assert seats.open(token, asha, CODE)[0].until < time() + 61
    with patch("app.identity.seats.time.time", return_value=time() + 61):
        assert seats.people(token) == {}
        with pytest.raises(InvalidLogin):
            seats.open(token, asha, CODE)
        with pytest.raises(InvalidLogin):
            add(seats, "asha", token, identity=old)


def test_one_code_for_each_person_and_a_limit_for_each_tablet() -> None:
    seats = Seats()
    token = add(seats, "asha")
    add(seats, "asha", token, code=OTHER)
    assert list(seats.people(token).values()) == ["Asha"]
    with patch("app.identity.seats._hash", return_value=b"x"):
        for n in range(MEMBERS - 1):
            add(seats, f"person-{n}", token)
        with pytest.raises(PolicyUnavailable):
            add(seats, "one-more", token)


@contextmanager
def tablet(working: list[bool]) -> Iterator[TestClient]:
    """`working` tells what the database says about the tablet."""

    class Conn:
        def scalar(self, *_: object) -> bool:
            return working[-1]

    @contextmanager
    def scoped(*_: object) -> Iterator[Conn]:
        yield Conn()

    app = create_identity_app(SETTINGS, create_engine("sqlite://"))
    with (
        patch.object(
            Provider, "begin", side_effect=lambda c, *_: SETTINGS.issuer + "/" + c.state
        ),
        patch.object(Access, "read", return_value="site"),
        patch("app.identity.routes.scoped_transaction", scoped),
        TestClient(
            app, base_url=SETTINGS.origin, headers={"origin": SETTINGS.origin},
            follow_redirects=False,
        ) as client,
    ):  # fmt: skip
        yield client


def sign_in(client: TestClient, subject: str) -> None:
    with patch.object(Provider, "finish", return_value=Identity(subject, time() + 900)):
        start = client.post("/api/v1/auth/login")
        state = start.headers["location"].split("/")[-1]
        csrf = client.get(f"/callback?code=ok&state={state}").json()["csrf"]
    client.headers["x-csrf-token"] = csrf
    chosen = client.post("/api/v1/me/context", json=PLACE.model_dump(mode="json"))
    client.headers["x-csrf-token"] = chosen.json()["csrf"]


def set_code(client: TestClient, name: str, code: str = CODE) -> int:
    body = {"device_id": str(TABLET), "name": name, "code": code}
    status: int = client.post("/api/v1/auth/unlock-code", json=body).status_code
    return status


def try_code(client: TestClient, name: str, code: str = CODE) -> Any:
    people = {p["name"]: p["id"] for p in client.get("/api/v1/auth/unlock").json()}
    client.headers.pop("x-csrf-token", None)
    answer = client.post(
        "/api/v1/auth/unlock",
        json={"person": people.get(name, "unknown-person-0"), "code": code},
    )
    if answer.status_code == 200:
        client.headers["x-csrf-token"] = answer.json()["csrf"]
    return answer


def test_two_people_take_turns_on_one_tablet() -> None:
    with tablet([True]) as client:
        sign_in(client, "asha")
        assert set_code(client, "Asha", "111111") == 422
        assert set_code(client, "Asha") == 204
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert client.get("/api/v1/me").status_code == 401
        sign_in(client, "bela")
        assert set_code(client, "Bela", OTHER) == 204

        assert try_code(client, "Asha", OTHER).status_code == 401
        # A wrong code does not lock out whoever is working.
        assert client.get("/api/v1/me").json()["account_id"] == "bela"
        before = client.cookies["__Host-di-care"]
        assert try_code(client, "Asha").json()["context"] == PLACE.model_dump(
            mode="json"
        )
        me = client.get("/api/v1/me").json()
        assert (me["account_id"], me["name"]) == ("asha", "Asha")
        assert me["expires_at"] <= time() + 900
        old = client.get("/api/v1/me", headers={"cookie": f"__Host-di-care={before}"})
        assert old.status_code == 401
        # Whoever signs out can take the code along.
        assert client.post("/api/v1/auth/unlock-code/forget").status_code == 204
        assert [p["name"] for p in client.get("/api/v1/auth/unlock").json()] == ["Bela"]


def test_a_stopped_tablet_or_an_ended_access_opens_nothing() -> None:
    working = [True]
    with tablet(working) as client:
        sign_in(client, "asha")
        set_code(client, "Asha")
        with patch.object(Access, "held", return_value=()):
            assert try_code(client, "Asha").status_code == 403
        assert client.get("/api/v1/auth/unlock").json() == []
        sign_in(client, "bela")
        set_code(client, "Bela")
        working.append(False)
        assert try_code(client, "Bela").status_code == 401
        assert client.get("/api/v1/auth/unlock").json() == []
        sign_in(client, "bela")
        assert set_code(client, "Bela") == 409


def test_a_code_needs_the_own_page_and_a_running_session() -> None:
    with tablet([True]) as client:
        assert set_code(client, "Asha") == 401
        sign_in(client, "asha")
        set_code(client, "Asha")
        body = {"person": "unknown-person-0", "code": CODE}
        foreign = {"origin": "https://foreign.invalid"}
        answer = client.post("/api/v1/auth/unlock", json=body, headers=foreign)
        assert answer.status_code == 403
        # The answer to malformed input never repeats a code.
        answer = client.post("/api/v1/auth/unlock", json=body | {"code": "27182899"})
        assert answer.status_code == 422 and "27182899" not in answer.text
