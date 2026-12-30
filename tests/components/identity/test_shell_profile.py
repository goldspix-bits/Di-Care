from time import time
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.identity.access import Access, Binding
from app.identity.oidc import Identity, Provider, Settings
from app.identity.routes import create_identity_app
from app.identity.scope import Scope
from app.identity.sessions import Session, Sessions


def test_profile_authentication_expiry_and_logout() -> None:
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(),
    )
    app = create_identity_app(settings, create_engine("sqlite://"))
    with (
        patch.object(
            Provider, "begin", side_effect=lambda c: settings.issuer + "/" + c.state
        ),
        patch.object(
            Provider, "finish", return_value=Identity("opaque-id", time() + 60)
        ),
        patch.object(Access, "contexts", return_value=[]),
        TestClient(
            app,
            base_url=settings.origin,
            headers={"origin": settings.origin},
            follow_redirects=False,
        ) as client,
    ):
        assert client.get("/api/v1/me").status_code == 401
        assert (
            client.get(
                "/api/v1/me", headers={"cookie": "__Host-di-care=invalid"}
            ).status_code
            == 401
        )
        start = client.post("/api/v1/auth/login")
        state = start.headers["location"].split("/")[-1]
        csrf = client.get(f"/callback?code=ok&state={state}").json()["csrf"]
        profile = client.get("/api/v1/me").json()
        assert profile["account_id"] == "opaque-id"
        assert profile["context"] is None and profile["actions"] == {}
        assert profile["person_id"] is None
        with patch(
            "app.identity.sessions.time.time", return_value=profile["expires_at"] + 1
        ):
            assert client.get("/api/v1/me").status_code == 401
        assert (
            client.post(
                "/api/v1/auth/logout", headers={"x-csrf-token": csrf}
            ).status_code
            == 204
        )
        assert client.get("/api/v1/me").status_code == 401


def test_profile_flags_follow_denied_action() -> None:
    scope = Scope(UUID(int=1), UUID(int=2), UUID(int=3), None, UUID(int=4))
    binding = Binding(subject="opaque-id", role="capture", scope=scope)
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(binding,),
    )
    app = create_identity_app(settings, create_engine("sqlite://"))
    session = Session(Identity("opaque-id", time() + 60), binding)

    def read(subject: str, current: Binding, action: str) -> str:
        if action == "roster.preview" or action.startswith(
            ("finance.", "metrics.", "summary.", "digest.")
        ):
            raise PermissionError
        return "site"

    with (
        patch.object(Sessions, "current", return_value=session),
        patch.object(Access, "contexts", return_value=[binding.selection]),
        patch.object(Access, "read", side_effect=read),
        TestClient(app, base_url=settings.origin) as client,
    ):
        response = client.get("/api/v1/me")
        assert response.status_code == 200
        assert response.json()["actions"] == {
            "site.read": True,
            "station.read": True,
            "roster.preview": False,
            "roster.commit": True,
            "roster.read": True,
            "roster.walk_in": True,
            "downtime.read": True,
            "downtime.review": True,
            "hardware.read": True,
            "hardware.register": True,
            "hardware.report": True,
            "hardware.supply": True,
            "session.read": True,
            "session.start": True,
            "session.terminate": True,
            "session.close_undelivered": True,
            "session.record_use": True,
            "stock.read": True,
            "stock.count": True,
            "stock.discard": True,
            "reuse.read": True,
            "reuse.request": True,
            "reuse.decide": True,
            "reuse.test": True,
            "stock.hold": True,
            "stock.reserve": True,
            "stock.transfer": True,
            "access.read": True,
            "access.request": True,
            "access.decide": True,
            "access.end": True,
            "place.read": True,
            "place.change": True,
            "place.request": True,
            "audit.search": True,
            "network.read": True,
            "monthly.read": True,
            "monthly.record": True,
            "stock.item.add": True,
            "stock.opening.read": True,
            "stock.opening.sign": True,
            "stock.receipt.read": True,
            "stock.receive": True,
            "variance.read": True,
            "loop.hold": True,
            "loop.contact": True,
            "loop.read": True,
            "loop.release": True,
            "reading.record": True,
            "fault.open": True,
            "fault.read": True,
            "fault.return": True,
            "handover.read": True,
            "handover.record": True,
            "handover.close": True,
            "handover.close_clinical": True,
            "followup.read": True,
            "followup.record": True,
            "followup.resolve": True,
            "device.sync": True,
            "device.enrol": True,
            "device.revoke": True,
            "sync.read": True,
            "stock.adjustment.read": True,
            "stock.adjustment.request": True,
            "stock.adjustment.decide": True,
            "finance.invoice.import": False,
            "finance.compare": False,
            "finance.review.read": False,
            "finance.expense.read": False,
            "finance.expense.request": False,
            "finance.expense.decide": False,
            "finance.rate.read": False,
            "finance.rate.request": False,
            "finance.rate.decide": False,
            "finance.rehearse": False,
            "finance.scheme.read": False,
            "finance.scheme.import": False,
            "assist.photo.read": True,
            "assist.bot.receive": True,
            "assist.phone.manage": True,
            "assist.briefing.decide": True,
            "assist.ask": True,
            "assist.camera.read": True,
            "assist.camera.send": True,
            "metrics.run": False,
            "metrics.read": False,
            "summary.read": False,
            "digest.read": False,
            "digest.make": False,
        }


def test_a_page_of_an_earlier_session_gets_nothing() -> None:
    scope = Scope(UUID(int=1), UUID(int=2), UUID(int=3), None, UUID(int=4))
    binding = Binding(subject="opaque-id", role="capture", scope=scope)
    settings = Settings(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(binding,),
    )
    app = create_identity_app(settings, create_engine("sqlite://"))
    session = Session(Identity("opaque-id", time() + 60), binding)
    place = f"/api/v1/sites/{scope.site_id}?operator_id={scope.operator_id}"
    with (
        patch.object(Sessions, "current", return_value=session),
        patch.object(Access, "contexts", return_value=[binding.selection]),
        patch.object(Access, "read", return_value="site"),
        TestClient(app, base_url=settings.origin) as client,
    ):
        for path in (
            "/api/v1/me", "/api/v1/me/contexts", "/api/v1/me/places", place,
            "/api/v1/stock-adjustments",
        ):  # fmt: skip
            for headers in ({}, {"x-session-view": session.csrf}):
                known = client.get(path, headers=headers)
                assert known.status_code != 409, (path, known.text)
            other = client.get(path, headers={"x-session-view": "other"})
            assert other.status_code == 409, (path, other.text)
            assert other.json()["code"] == "session_changed"
