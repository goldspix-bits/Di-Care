import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from time import time
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app.identity.routes as routes
from app.identity.access import Access, Binding, FixedRoles
from app.identity.oidc import Challenge, Identity, Provider, Settings, StepUp
from app.identity.proof import Evidence, Proof
from app.identity.scope import Scope

ORIGIN = "https://app.example"
SCOPES = [
    Scope(*(UUID(int=i) for i in ids)) for ids in ((1, 2, 3, 4, 5), (1, 2, 3, 6, 7))
]
ASK = {"action": "loop.release", "object_ref": "loop/1"}


class Approver(FixedRoles):
    def allows(self, binding: Binding, action: str) -> bool:
        return action == "loop.release" or super().allows(binding, action)


class Page:
    """One signed-in browser, with the provider and storage replaced."""

    def __init__(self, client: TestClient, stored: list[tuple[Any, ...]]) -> None:
        self.client = client
        self.stored = stored
        self.answer: Identity | Exception = Identity("actor", time() + 600)
        self.asked: list[str | None] = []

    def begin(self, challenge: Challenge, acr: str | None = None) -> str:
        self.asked.append(acr)
        return "https://id.example/auth?state=" + challenge.state

    def finish(self, challenge: Challenge, code: str) -> Identity:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def state(self, location: str) -> str:
        return parse_qs(urlsplit(location).query)["state"][0]

    def select(self, index: int = 0) -> None:
        scope = SCOPES[index]
        result = self.client.post(
            "/api/v1/me/context",
            json={
                "operator_id": str(scope.operator_id),
                "site_id": str(scope.site_id),
                "entity_id": str(scope.entity_id),
            },
        )
        assert result.status_code == 200
        self.client.headers["x-csrf-token"] = result.json()["csrf"]

    def ask(self) -> str:
        result = self.client.post("/api/v1/auth/step-up", json=ASK)
        assert result.status_code == 200, result.text
        return self.state(result.json()["location"])

    def back(self, state: str) -> Any:
        return self.client.get(f"/callback?code=code&state={state}")


@contextmanager
def signed_in(
    policy: FixedRoles | None = None, step_up: StepUp | None = StepUp(acr="mfa")
) -> Iterator[Page]:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin=ORIGIN,
        bindings=tuple(
            Binding(subject="actor", role="capture", scope=s) for s in SCOPES
        ),
        step_up=step_up,
    )
    policy = policy or Approver()
    app = routes.create_identity_app(settings, create_engine("sqlite://"), policy)
    stored: list[tuple[Any, ...]] = []

    def read(self: Access, subject: str, binding: Binding, action: str) -> str:
        if not policy.allows(binding, action):
            raise PermissionError
        return "site"

    @contextmanager
    def transaction(engine: object, scope: Scope) -> Iterator[None]:
        yield None

    def store(
        conn: None, scope: Scope, action: str, target: str, evidence: Evidence
    ) -> Proof:
        stored.append((scope, action, target, evidence.acr))
        return Proof(UUID(int=99), datetime(2026, 12, 1, tzinfo=UTC))

    with TestClient(
        app, base_url=ORIGIN, headers={"origin": ORIGIN}, follow_redirects=False
    ) as client:
        page = Page(client, stored)
        with (
            patch.object(Provider, "begin", side_effect=page.begin),
            patch.object(Provider, "finish", side_effect=page.finish),
            patch.object(Access, "read", read),
            patch.object(routes, "scoped_transaction", transaction),
            patch.object(routes, "issue_proof", store),
        ):
            start = client.post("/api/v1/auth/login")
            done = page.back(page.state(start.headers["location"]))
            client.headers["x-csrf-token"] = done.json()["csrf"]
            yield page


def fresh(subject: str = "actor", acr: str | None = "mfa", age: float = 0) -> Identity:
    return Identity(subject, time() + 600, acr, int(time() - age))


def test_a_second_factor_gives_one_proof_and_keeps_the_session() -> None:
    with signed_in() as page:
        page.select()
        state = page.ask()
        assert page.asked == [None, "mfa"]
        page.answer = fresh()
        done = page.back(state)
        assert done.status_code == 200
        assert done.json() == {
            "proof_id": str(UUID(int=99)),
            "expires_at": "2026-12-01T00:00:00Z",
        }
        assert page.stored == [(SCOPES[0], "loop.release", "loop/1", "mfa")]
        assert "set-cookie" not in done.headers
        assert page.client.get("/api/v1/me/contexts").status_code == 200
        assert page.back(state).status_code == 401, "the answer was used already"


@pytest.mark.parametrize(
    "answer",
    [
        fresh(acr="password"),
        fresh(acr=None),
        fresh(subject="somebody-else"),
        fresh(age=120),
        Identity("actor", time() + 600, "mfa", None),
    ],
)
def test_weak_foreign_or_old_evidence_gives_no_proof(answer: Identity) -> None:
    with signed_in() as page:
        page.select()
        state = page.ask()
        page.answer = answer
        result = page.back(state)
        assert (result.status_code, result.json()["code"]) == (403, "step_up_required")
        assert page.stored == []
        assert page.client.get("/api/v1/me/contexts").status_code == 200


def test_changing_the_context_cancels_a_running_step_up() -> None:
    with signed_in() as page:
        page.select()
        state = page.ask()
        page.select(1)
        page.answer = fresh()
        assert page.back(state).status_code == 401
        assert page.stored == []


@pytest.mark.parametrize("ending", ["logout", "switch"])
def test_a_session_that_ends_meanwhile_gets_no_proof(ending: str) -> None:
    with signed_in() as page:
        page.select()
        state = page.ask()
        page.answer = fresh()
        given: Any = vars(routes)["issue_proof"]

        def slow(*args: Any) -> Proof:
            """The person leaves while the database still works."""
            if ending == "switch":
                page.select(1)
            else:
                assert page.client.post("/api/v1/auth/logout").status_code < 400
            done: Proof = given(*args)
            return done

        with patch.object(routes, "issue_proof", slow):
            result = page.back(state)
        assert (result.status_code, result.json()["code"]) == (401, "login_required")


def test_a_newer_step_up_replaces_the_older_one() -> None:
    with signed_in() as page:
        page.select()
        old, new = page.ask(), page.ask()
        page.answer = fresh()
        assert page.back(old).status_code == 401
        assert page.back(new).status_code == 200


def test_step_up_needs_a_context_a_token_a_known_action_and_the_right() -> None:
    url = "/api/v1/auth/step-up"
    with signed_in() as page:
        assert page.client.post(url, json=ASK).status_code == 403, "no context"
        page.select()
        for body in (
            {**ASK, "action": "site.read"},
            {**ASK, "object_ref": "loop 1"},
            {**ASK, "principal_id": "someone"},
        ):
            assert page.client.post(url, json=body).status_code == 422
        token = page.client.headers.pop("x-csrf-token")
        assert page.client.post(url, json=ASK).status_code == 403
        page.client.headers["x-csrf-token"] = token
        assert len(page.asked) == 1
    with signed_in(FixedRoles()) as page:
        page.select()
        assert page.client.post(url, json=ASK).status_code == 403, "no role allows it"
    with signed_in(step_up=None) as page:
        page.select()
        result = page.client.post(url, json=ASK)
        assert (result.status_code, result.json()["code"]) == (
            403,
            "step_up_unavailable",
        )


def test_the_login_request_marks_the_level_as_essential() -> None:
    settings = Settings(
        issuer="https://id.example", client_id="client", origin=ORIGIN, bindings=()
    )
    with patch.object(
        Provider,
        "metadata",
        return_value={"authorization_endpoint": "https://id.example/auth"},
    ):
        plain = parse_qs(urlsplit(Provider(settings).begin(Challenge())).query)
        strong = parse_qs(urlsplit(Provider(settings).begin(Challenge(), "mfa")).query)
    assert "claims" not in plain
    assert json.loads(strong["claims"][0]) == {
        "id_token": {"acr": {"essential": True, "values": ["mfa"]}}
    }
    assert strong["prompt"] == ["login"]


def test_the_accepted_actions_are_exactly_the_privileged_ones() -> None:
    from typing import get_args

    from app.identity.access import _ROLES, PRIVILEGED

    names = get_args(routes.StepUpAsk.model_fields["action"].annotation)
    assert set(names) == PRIVILEGED
    # One role for each decision, and neither records its own evidence.
    assert {
        role: PRIVILEGED & held for role, held in _ROLES.items() if PRIVILEGED & held
    } == {
        "release": {"loop.release"},
        "checker": {"stock.adjustment.decide"},
        "approver": {"finance.expense.decide", "finance.rate.decide"},
        # It also asks. The database refuses to let one person do both.
        "admin": {"access.decide"},
        "medical": {"reuse.decide"},
        "manager": {"stock.opening.sign"},
    }
    assert not _ROLES["release"] & {"reading.record", "loop.hold", "loop.contact"}
    assert not _ROLES["checker"] & {"stock.count", "stock.adjustment.request"}
    assert not _ROLES["medical"] & {"reuse.request", "reuse.test"}
    assert "stock.receive" not in _ROLES["manager"]
    entered = {"finance.expense.request", "finance.expense.export"}
    assert not _ROLES["approver"] & entered
