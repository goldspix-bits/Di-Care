from hashlib import sha256
from time import time
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Binding
from app.identity.oidc import Challenge, Identity, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.sessions import Session, Sessions
from app.roster.preview import Preview
from app.roster.service import ScopedPreview


def test_preview_route_requires_session_origin_csrf_and_selected_scope() -> None:
    origin = "https://app.example"
    binding = Binding(
        subject="synthetic",
        role="capture",
        scope=Scope(*(UUID(int=value) for value in range(1, 6))),
    )
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin=origin,
        bindings=(binding,),
    )
    identity = Identity(binding.subject, time() + 100)
    session = Session(identity, binding)
    unselected = Session(identity)
    content = b"synthetic test"
    url = "/api/v1/rosters/preview"
    headers = {
        "Origin": origin,
        "X-CSRF-Token": session.csrf,
        "Content-Type": "text/csv",
    }
    sessions = Sessions()
    challenge = Challenge()
    pending = sessions.issue(challenge)
    sessions.consume(pending, challenge.state)
    with patch("app.identity.routes.Sessions", return_value=sessions):
        app = create_identity_app(settings, create_engine("sqlite://"))
    expected = ScopedPreview(
        Preview("register", sha256(content).hexdigest(), 0, (), (), ()), None
    )
    with TestClient(app, base_url=origin) as client:
        assert client.post(url, content=content, headers=headers).status_code == 401
        client.cookies.set("__Host-di-care", sessions.issue(unselected, pending))
        assert (
            client.post(
                url,
                content=content,
                headers={**headers, "X-CSRF-Token": unselected.csrf},
            ).status_code
            == 403
        )
        client.cookies.set(
            "__Host-di-care", sessions.issue(session, client.cookies["__Host-di-care"])
        )
        assert (
            client.post(
                url,
                content=content,
                headers={**headers, "Origin": "https://other.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                url, content=content, headers={**headers, "X-CSRF-Token": "wrong"}
            ).status_code
            == 403
        )
        with patch(
            "app.identity.routes.scoped_preview", return_value=expected
        ) as service:
            response = client.post(url, content=content, headers=headers)
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert response.json()["preview"]["checksum"] == sha256(content).hexdigest()
            assert service.call_args.args[1:] == (
                binding.subject,
                binding,
                content,
                None,
            )
