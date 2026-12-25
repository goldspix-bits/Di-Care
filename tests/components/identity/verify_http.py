"""Run via stdin against a disposable, migrated Compose stack, after restore checks."""

import json
import os
import secrets
import time
from html.parser import HTMLParser
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import uvicorn
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

ORIGIN = "http://127.0.0.1:8765"
ISSUER = "http://oidc:8080/realms/di-care-demo"
A, B, SITE, OTHER, X, Y, GRANT = (str(UUID(int=i)) for i in range(1, 8))
AVERY = "6eab261a-6fc6-4779-bd00-000000000001"
BLAIR = "6eab261a-6fc6-4779-bd00-000000000002"
SITE_GRANT = str(UUID(int=13))
PRIMARY = {"operator_id": A, "site_id": SITE, "entity_id": X}
SECOND = {**PRIMARY, "operator_id": B}
SITE_ONLY = {**PRIMARY, "entity_id": None}
CONTEXT = "/api/v1/me/context"
COOKIE = "di-care-demo"


class LoginForm(HTMLParser):
    action: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if tag == "form" and data.get("id") == "kc-form-login":
            self.action = data.get("action")


def stale(cookie: str) -> None:
    response = httpx.get(
        ORIGIN + CONTEXT + "s",
        headers={"Cookie": f"{COOKIE}={cookie}"},
        trust_env=False,
    )
    assert response.status_code == 401


def login(client: httpx.Client, name: str) -> str:
    previous = client.cookies.get(COOKIE)
    start = client.post("/api/v1/auth/login")
    assert start.status_code == 303 and start.headers["Clear-Site-Data"] == '"cache"'
    if previous:
        stale(previous)
    endpoint = start.headers["location"]
    assert endpoint.startswith(ISSUER + "/")
    params = parse_qs(urlsplit(endpoint).query)
    assert params["prompt"] == ["login"] and params["code_challenge_method"] == ["S256"]
    assert client.get("/callback?state=wrong&code=forged").status_code == 401
    cookies = CookieJar(policy=DefaultCookiePolicy(secure_protocols=("http",)))
    with httpx.Client(trust_env=False, cookies=cookies, timeout=15) as provider:
        page = provider.get(endpoint)
        page.raise_for_status()
        form = LoginForm()
        form.feed(page.text)
        assert form.action and form.action.startswith(ISSUER + "/")
        request = provider.build_request(
            "POST",
            form.action,
            data={"username": name + ".demo", "password": "demo-login-" + name},
        )
        provider.cookies.set_cookie_header(request)
        result = provider.send(request)
        assert result.is_redirect, f"Provider status {result.status_code}"
        redirect = result.headers["location"]
    assert redirect.startswith(ORIGIN + "/callback?")
    response = client.get(redirect)
    assert response.status_code == 200, f"Callback status {response.status_code}"
    assert response.headers["cache-control"] == "no-store"
    assert "HttpOnly" in response.headers["set-cookie"]
    assert client.get(redirect).status_code == 401
    return str(response.json()["csrf"])


def read(
    client: httpx.Client, operator: str = A, site: str = SITE, entity: str | None = X
) -> httpx.Response:
    params = {"operator_id": operator}
    if entity is not None:
        params["entity_id"] = entity
    return client.get("/api/v1/sites/" + site, params=params)


def exercise(admin: Engine, client: httpx.Client) -> None:
    assert client.get("/api/v1/me").status_code == 401
    assert read(client).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login", headers={"Origin": "https://foreign.invalid"}
        ).status_code
        == 403
    )
    csrf = login(client, "avery")
    profile = client.get("/api/v1/me").json()
    assert profile["account_id"] == AVERY and profile["context"] is None
    assert profile["expires_at"] > time.time() and profile["actions"] == {}
    choices = client.get(CONTEXT + "s")
    assert choices.json() == [PRIMARY, SITE_ONLY]
    assert read(client).status_code == 403
    assert client.post(CONTEXT, json=PRIMARY).status_code == 403
    client.headers["x-csrf-token"] = csrf
    assert (
        client.post(
            CONTEXT, json={**PRIMARY, "principal_id": BLAIR, "role": "admin"}
        ).status_code
        == 422
    )
    for context in (SECOND, {**PRIMARY, "site_id": OTHER}, {**PRIMARY, "entity_id": Y}):
        assert client.post(CONTEXT, json=context).status_code == 403
    for selected in (SITE_ONLY, PRIMARY):
        old = client.cookies[COOKIE]
        result = client.post(CONTEXT, json=selected)
        assert result.status_code == 200
        client.headers["x-csrf-token"] = result.json()["csrf"]
        profile = client.get("/api/v1/me").json()
        assert profile["context"] == selected
        assert profile["person_id"] == AVERY
        assert profile["actions"] == {
            action: True
            for action in (
                "site.read",
                "station.read",
                "roster.preview",
                "roster.commit",
                "roster.read",
                "downtime.read",
                "hardware.read",
                "hardware.report",
                "session.read",
                "session.start",
                "session.terminate",
                "session.close_undelivered",
                "session.record_use",
                "stock.read",
                "stock.count",
                "stock.discard",
                "reuse.read",
                "reuse.test",
                "stock.hold",
                "stock.reserve",
                "stock.transfer",
                "variance.read",
                "loop.hold",
                "loop.contact",
                "loop.read",
                "reading.record",
                "fault.open",
                "fault.read",
                "fault.return",
                "handover.read",
                "handover.record",
                "handover.close",
                "handover.close_clinical",
                "followup.read",
                "followup.record",
                "followup.resolve",
                "device.sync",
                "stock.adjustment.read",
                "assist.ask",
                "assist.bot.receive",
                "assist.camera.read",
                "assist.camera.send",
                "assist.photo.read",
                "stock.adjustment.request",
            )
        } | {
            action: False
            for action in (
                "loop.release",
                "assist.briefing.decide",
                "assist.phone.manage",
                "roster.walk_in",
                "downtime.review",
                "hardware.register",
                "hardware.supply",
                "reuse.request",
                "reuse.decide",
                "stock.adjustment.decide",
                "access.read",
                "access.request",
                "access.decide",
                "access.end",
                "place.read",
                "place.change",
                "place.request",
                "audit.search",
                "network.read",
                "monthly.read",
                "monthly.record",
                "stock.item.add",
                "stock.opening.read",
                "stock.opening.sign",
                "stock.receipt.read",
                "stock.receive",
                "sync.read",
                "device.revoke",
                "device.enrol",
                "finance.invoice.import",
                "finance.compare",
                "finance.review.read",
                "finance.expense.read",
                "finance.expense.request",
                "finance.expense.decide",
                "finance.rate.read",
                "finance.rate.request",
                "finance.rehearse",
                "finance.scheme.import",
                "finance.scheme.read",
                "finance.rate.decide",
                "metrics.run",
                "metrics.read",
                "summary.read",
                "digest.read",
                "digest.make",
            )
        }
        stale(old)
        assert read(client, entity=selected["entity_id"]).json() == {"local_key": SITE}
        assert (
            read(client, entity=X if selected == SITE_ONLY else None).status_code == 403
        )
    for foreign in (
        read(client, operator=B),
        read(client, site=OTHER),
        read(client, entity=Y),
    ):
        assert foreign.status_code == 403 and "local_key" not in foreign.text
    for route in ("/api/v1/approvals", "/api/v1/clearance"):
        assert client.post(route).status_code == 404
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "REVOKE EXECUTE ON FUNCTION public.scope_active() FROM scope_reader"
        )
    assert read(client).status_code == 503
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "GRANT EXECUTE ON FUNCTION public.scope_active() TO scope_reader"
        )
    assert read(client).status_code == 200
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE principal SET issuer='different' WHERE operator_id=%s AND id=%s",
            (A, AVERY),
        )
    assert read(client).status_code == 403
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE principal SET issuer=%s WHERE operator_id=%s AND id=%s",
            (ISSUER, A, AVERY),
        )
        conn.exec_driver_sql(
            "UPDATE assignment SET expires_at=now() WHERE operator_id=%s AND id=%s",
            (A, GRANT),
        )
    assert read(client).status_code == 403
    assert client.post(CONTEXT, json=PRIMARY).status_code == 403
    assert client.get(CONTEXT + "s").json() == [SITE_ONLY]
    client.headers["x-csrf-token"] = client.post(CONTEXT, json=SITE_ONLY).json()["csrf"]
    assert read(client, entity=None).status_code == 200
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at=now() WHERE operator_id=%s AND id=%s",
            (A, SITE_GRANT),
        )
    assert read(client, entity=None).status_code == 403
    assert client.get(CONTEXT + "s").status_code == 403
    client.headers["x-csrf-token"] = login(client, "blair")
    assert client.get(CONTEXT + "s").json() == [SECOND]
    assert read(client, operator=B).status_code == 403
    client.headers["x-csrf-token"] = client.post(CONTEXT, json=SECOND).json()["csrf"]
    assert (
        read(client).status_code == 403 and read(client, operator=B).status_code == 200
    )
    old = client.cookies[COOKIE]
    logout = client.post("/api/v1/auth/logout")
    assert logout.status_code == 204 and COOKIE not in client.cookies
    assert logout.headers["clear-site-data"] == '"cache"'
    stale(old)


def main() -> None:
    source = make_url(os.environ["DATABASE_URL"])
    assert source.host == "postgres" and source.database == "di_care"
    url = source.set(database="scope_upgrade")
    admin = create_engine(url)
    password = secrets.token_hex(24)
    with admin.begin() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0003"
        for table in ("observation", "import_batch"):
            assert (
                conn.scalar(
                    text(f"""SELECT count(*) FROM {table} t JOIN principal p
                ON (p.operator_id,p.id)=(t.operator_id,t.actor_id) WHERE t.origin='synthetic'""")
                )
                == conn.scalar(text(f"SELECT count(*) FROM {table}"))
                > 0
            )
        conn.exec_driver_sql("UPDATE principal SET issuer=%s", (ISSUER,))
        conn.exec_driver_sql(
            f"CREATE ROLE scope_http LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}' IN ROLE scope_reader"
        )
    bindings = [
        dict(
            subject=person,
            role="capture",
            scope={**selection, "principal_id": person, "assignment_id": grant},
        )
        for selection, person, grant in (
            (PRIMARY, AVERY, GRANT),
            (SITE_ONLY, AVERY, SITE_GRANT),
            (SECOND, BLAIR, GRANT),
        )
    ]
    with TemporaryDirectory() as folder:
        path = Path(folder) / "identity.json"
        path.write_text(
            json.dumps(
                dict(
                    origin=ORIGIN,
                    issuer=ISSUER,
                    client_id="di-care-local",
                    local_demo=True,
                    bindings=bindings,
                )
            )
        )
        os.environ["DI_CARE_IDENTITY_CONFIG"] = str(path)
        os.environ["IDENTITY_DATABASE_URL"] = url.set(
            username="scope_http", password=password
        ).render_as_string(hide_password=False)
        from app.main import app, engine

        server = uvicorn.Server(
            uvicorn.Config(
                app, host="127.0.0.1", port=8765, access_log=False, log_level="warning"
            )
        )
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            with engine.connect() as conn:
                pid = conn.scalar(text("SELECT pg_backend_pid()"))
            with httpx.Client(
                base_url=ORIGIN, headers={"Origin": ORIGIN}, trust_env=False, timeout=20
            ) as client:
                exercise(admin, client)
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT pg_backend_pid()")) == pid
                assert not conn.scalar(text("SELECT public.scope_active()"))
                assert not conn.scalar(text("SELECT count(*) FROM site"))
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            engine.dispose()
        assert not thread.is_alive()
    print(
        "Verified HTTP login, context isolation, expiry, revocation, outage, switch, logout and pool reuse."
    )


if __name__ == "__main__":
    main()
