"""Read as one manager, fail as another person, and look at the rows."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import Engine

FIRST = {
    "operator_id": "00000000-0000-0000-0000-000000000001",
    "site_id": "00000000-0000-0000-0000-000000000003",
    "entity_id": "00000000-0000-0000-0000-000000000005",
}
AVERY, BLAIR = (f"6eab261a-6fc6-4779-bd00-{n:012}" for n in (1, 2))
INBOX = "/api/v1/digests"


def exercise(
    admin: Engine, client: httpx.Client, login: Callable[[httpx.Client, str], str]
) -> None:
    def choose(name: str) -> None:
        client.headers["x-csrf-token"] = login(client, name)
        chosen = client.post("/api/v1/me/context", json=FIRST)
        assert chosen.status_code == 200
        client.headers["x-csrf-token"] = chosen.json()["csrf"]

    def run(sql: str, *values: Any) -> Any:
        with admin.begin() as conn:
            found = conn.exec_driver_sql(sql, values)
            return [tuple(row) for row in found] if found.returns_rows else None

    ((start,),) = run("SELECT coalesce(max(audit_id), 0) FROM read_audit")

    def rows() -> list[tuple[Any, ...]]:
        found: list[tuple[Any, ...]] = run(
            """SELECT actor_id::text, operation, object_ref, decision, site_id::text,
                      entity_id::text FROM read_audit WHERE audit_id > %s
               ORDER BY audit_id""",
            start,
        )
        assert {row[4:] for row in found} <= {(FIRST["site_id"], FIRST["entity_id"])}
        return [row[:4] for row in found]

    choose("blair")
    assert rows() == []
    listed = client.get(INBOX).json()["digests"]
    digest = listed[0]["digest_id"]
    foreign = str(uuid4())
    assert client.get(f"{INBOX}/{digest}").status_code == 200
    assert client.get(f"{INBOX}/{digest}/pdf").status_code == 200
    assert client.get(f"{INBOX}/{foreign}").status_code == 404
    expected = [
        (BLAIR, "listDigests", "", "allowed"),
        (BLAIR, "readDigest", digest, "allowed"),
        (BLAIR, "readDigestPdf", digest, "allowed"),
        (BLAIR, "readDigest", foreign, "denied"),
    ]
    assert rows() == expected, rows()

    # Another person with the same link, on the same device.
    choose("avery")
    assert client.get(f"{INBOX}/{digest}/pdf").status_code == 403
    expected.append((AVERY, "readDigestPdf", digest, "denied"))
    assert rows() == expected, rows()
    client.cookies.clear()
    assert client.get(f"{INBOX}/{digest}/pdf").status_code == 401
    assert rows() == expected

    # Without the right to write the row, nothing is shown.
    choose("blair")
    run("REVOKE INSERT ON public.read_audit FROM scope_reader")
    try:
        closed = client.get(f"{INBOX}/{digest}")
    finally:
        run("GRANT INSERT ON public.read_audit TO scope_reader")
    assert closed.status_code == 503 and "content" not in closed.json(), closed.text
    assert rows() == expected
    assert client.get(f"{INBOX}/{digest}").status_code == 200

    # The rows never change, and the application cannot look at them.
    ((readable,),) = run(
        "SELECT has_table_privilege('scope_reader', 'public.read_audit', 'SELECT')"
    )
    assert not readable
    for change in ("UPDATE read_audit SET decision='denied'", "DELETE FROM read_audit"):
        try:
            run(change)
        except Exception as error:
            assert "append-only" in str(error), error
        else:
            raise AssertionError("An audit row was changed")
    print("Verified that each read leaves one audit row, and none is shown without it.")
