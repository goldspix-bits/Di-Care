"""Reports from the real sender's form, through the service, into the registry."""

from argparse import Namespace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.collector.__main__ import overview, run
from app.collector.receive import create_app


def verify(owner: Engine) -> None:
    """`owner` is the superuser of an empty database."""
    run(owner, Namespace(does="prepare"))
    logins = {}
    with owner.begin() as conn:
        for login, role in (("mail", "receiver"), ("priya", "staff")):
            name, secret = f"{login}_{uuid4().hex[:8]}", uuid4().hex
            conn.exec_driver_sql(
                f"CREATE ROLE {name} LOGIN PASSWORD '{secret}' IN ROLE collector_{role}"
            )
            logins[login] = create_engine(owner.url.set(username=name, password=secret))
    mail, priya = logins["mail"], logins["priya"]
    client = TestClient(create_app(mail))
    today = datetime.now(UTC).date()
    monday = today - timedelta(days=today.weekday())

    def send(who: UUID, event: str, status: int = 204, **more: object) -> None:
        body = {
            "deployment_id": str(who), "deployment_type": "self_hosted",
            "release": "0.1.0", "event": event, **more,
        }  # fmt: skip
        answer = client.post("/v1/reports", json=body)
        assert answer.status_code == status, (body, answer.status_code)

    first, second, silent = uuid4(), uuid4(), uuid4()
    for _ in range(2):  # A repeated report changes nothing.
        send(first, "install")
        send(second, "install", deployment_type="managed")
        send(silent, "install")
    send(first, "upgrade", release="0.2.0")
    weeks = [str(monday - timedelta(days=7 * n)) for n in (1, 2)]
    # They were set up three weeks ago.
    with owner.begin() as conn:
        conn.execute(
            text("UPDATE installation SET first_seen = :then"),
            {"then": datetime.now(UTC) - timedelta(days=21)},
        )
    send(first, "week", week_start=weeks[0], scan_used=True, release="0.2.0")
    send(first, "week", week_start=weeks[0], scan_used=False, release="0.2.0")
    send(
        second, "week", week_start=weeks[0], scan_used=False, deployment_type="managed"
    )
    for wrong in (
        {"week_start": str(monday), "scan_used": True},
        {"week_start": str(monday - timedelta(days=6)), "scan_used": True},
        {"week_start": str(monday - timedelta(days=700)), "scan_used": True},
        {"week_start": weeks[1]},
    ):
        send(first, "week", 422, **wrong)
    send(first, "install", 422, scan_used=True)
    send(uuid4(), "install", 422, release="<b>1</b>")

    def rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
        with engine.begin() as conn:
            return [tuple(row) for row in conn.execute(text(sql))]

    assert rows(owner, "SELECT count(*) FROM installation") == [(3,)]
    assert rows(
        priya,
        "SELECT week_start::text, kind, using_scans, reported, unknown FROM weeks()",
    ) == [
        (weeks[0], "managed", 0, 1, 0),
        (weeks[0], "self_hosted", 1, 1, 1),
        (weeks[1], "managed", 0, 0, 1),
        (weeks[1], "self_hosted", 0, 0, 2),
    ]
    # Two installations of one organisation count once. The third stays without a name.
    both = Namespace(
        does="register", organisation="Made-up Care", installation=[first, second]
    )
    run(priya, both)
    run(priya, both)
    shown = overview(priya)
    assert "Registered organisations: 1" in shown and "not registered" in shown
    assert "Self-hosted: 2" in shown and "Managed: 1" in shown
    for refused in (
        Namespace(does="register", organisation="Another", installation=[first]),
        Namespace(does="register", organisation="Another", installation=[uuid4()]),
    ):
        try:
            run(priya, refused)
        except DBAPIError:
            pass
        else:
            raise AssertionError("Linked what belongs to nobody or to another one")
    assert rows(owner, "SELECT count(*) FROM organisation") == [(1,)]

    # Neither login can read a table, and the service cannot read the registry.
    for engine, sql in (
        (mail, "SELECT * FROM installation"),
        (mail, "SELECT * FROM installations()"),
        (mail, "SELECT forget(gen_random_uuid())"),
        (priya, "SELECT * FROM raw_report"),
        (priya, "SELECT * FROM registry_audit"),
    ):
        try:
            rows(engine, sql)
        except DBAPIError as error:
            assert getattr(error.orig, "sqlstate", "") == "42501"
        else:
            raise AssertionError(f"Allowed: {sql}")
    people = rows(owner, "SELECT DISTINCT person FROM registry_audit")
    assert people == [(priya.url.username,)]

    # Single reports end after 90 days. What was counted stays.
    with owner.begin() as conn:
        conn.execute(
            text("UPDATE raw_report SET received_at = now() - interval '91 days'")
        )
    assert run(priya, Namespace(does="expire")) == "6 reports deleted."
    assert rows(owner, "SELECT count(*) FROM reported_week") == [(2,)]
    for one in (first, second):
        run(priya, Namespace(does="forget", installation=one))
    assert rows(owner, "SELECT count(*) FROM organisation") == [(0,)]
    assert rows(owner, "SELECT count(*) FROM reported_week") == [(0,)]
    assert rows(
        owner,
        f"SELECT count(*) FROM registry_audit WHERE action LIKE '%{first}%'",
    ) == [(0,)]
    mail.dispose()
    priya.dispose()
    print(
        "Verified a registry that counts once, forgets on request and knows no address."
    )
