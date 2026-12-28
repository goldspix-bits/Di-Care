from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import time
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine

from app.identity.access import Access
from app.identity.oidc import Challenge, Identity, InvalidLogin, Provider, Settings
from app.identity.routes import create_identity_app
from app.identity.sessions import Session, Sessions


def test_account_switch_cancels_inflight_login() -> None:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(),
    )
    app = create_identity_app(settings, create_engine("sqlite://"))
    started, resume = Event(), Event()

    def finish(challenge: Challenge, code: str) -> Identity:
        if code == "delayed":
            started.set()
            assert resume.wait(10)
        return Identity(code, time() + 60)

    with (
        patch.object(
            Provider, "begin", side_effect=lambda c: settings.issuer + "/" + c.state
        ),
        patch.object(Provider, "finish", side_effect=finish),
        patch.object(Access, "contexts", return_value=[]),
        TestClient(
            app,
            base_url=settings.origin,
            headers={"origin": settings.origin},
            follow_redirects=False,
        ) as client,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        first = client.post("/api/v1/auth/login")
        state = first.headers["location"].split("/")[-1]
        delayed = executor.submit(client.get, f"/callback?code=delayed&state={state}")
        try:
            assert started.wait(10)
            assert client.get(f"/callback?code=replay&state={state}").status_code == 401
            switched = client.post("/api/v1/auth/login")
        finally:
            resume.set()
        rejected = delayed.result(timeout=10)
        assert rejected.status_code == 401
        assert "set-cookie" not in rejected.headers
        assert client.get("/api/v1/me/contexts").status_code == 401
        fresh = switched.headers["location"].split("/")[-1]
        assert client.get(f"/callback?code=fresh&state={fresh}").status_code == 200
        assert client.get("/api/v1/me/contexts").status_code == 200


def test_logout_invalidates_concurrently_rotated_cookie() -> None:
    sessions = Sessions()
    session = Session(Identity("actor", time() + 60))
    challenge = Challenge()
    pending = sessions.issue(challenge)
    sessions.consume(pending, challenge.state)
    old = sessions.issue(session, pending)
    started, resume = Event(), Event()

    def logout() -> None:
        assert sessions.current(old) == session
        started.set()
        assert resume.wait(10)
        sessions.revoke(old)

    with ThreadPoolExecutor(max_workers=1) as executor:
        task = executor.submit(logout)
        try:
            assert started.wait(10)
            rotated = sessions.issue(session, old)
            newest = sessions.issue(session, rotated)
        finally:
            resume.set()
        task.result(timeout=10)
    with pytest.raises(InvalidLogin):
        sessions.current(newest)


def test_a_centre_has_one_limit_for_its_counts() -> None:
    one = dict(
        operator_id=UUID(int=1), site_id=UUID(int=2), currency="INR",
        value_threshold_minor=12_000,
    )  # fmt: skip
    given = dict(
        issuer="https://id.example", client_id="client", origin="https://app.example",
        assignments="database",
    )  # fmt: skip
    entity = {**one, "entity_id": UUID(int=3)}
    assert (
        len(Settings.model_validate({**given, "variance": [one, entity]}).variance) == 2
    )
    with pytest.raises(ValidationError, match="two entries"):
        Settings.model_validate(
            {**given, "variance": [one, {**one, "value_threshold_minor": 500}]}
        )
