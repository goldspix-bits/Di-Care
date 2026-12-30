"""Seal old files, change the key, stop halfway, go on, and open an older backup."""

import hashlib
from base64 import b64encode
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.patients.__main__ import reseal, status
from app.patients.keys import OperatorKeys, PatientKeyError, PatientKeys

OPERATOR = UUID("00000000-0000-4000-8000-000000530001")
SITE = UUID("00000000-0000-4000-8000-000000530002")
MARKER = b"MARKER-53b1 supplier and bank account"
NAMES = {"one": b"3" * 32, "two": b"4" * 32}


def ring(current: str, *names: str) -> PatientKeys:
    held = {n: b64encode(NAMES[n]).decode() for n in names or (current,)}
    return PatientKeys(operators={OPERATOR: OperatorKeys(current=current, keys=held)})


class Stopped(Exception):
    pass


def verify(admin: Engine, runtime: Engine) -> None:
    files = {
        uuid4(): b"\xff\xd8\xff" + MARKER + bytes([n]) * (n * 40_000) for n in range(6)
    }
    names = sorted(files)

    def put(name: UUID, body: bytes) -> dict[str, Any]:
        return dict(
            operator=OPERATOR, site=SITE, id=name, body=body, size=len(files[name]),
            print=hashlib.sha256(files[name]).hexdigest(), actor=uuid4(),
        )  # fmt: skip

    def stored() -> dict[UUID, bytes]:
        with admin.connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT id, body FROM evidence_file WHERE operator_id = %s", (OPERATOR,)
            )
            return {row.id: bytes(row.body) for row in rows}

    def facts() -> str:
        with admin.connect() as conn:
            return conn.exec_driver_sql(
                """SELECT string_agg((to_jsonb(e) - 'body')::text, '|' ORDER BY id)
                   FROM evidence_file e WHERE operator_id = %s""",
                (OPERATOR,),
            ).scalar_one()

    def opened(keys: PatientKeys, held: dict[UUID, bytes]) -> bool:
        return all(
            keys.open_file(OPERATOR, name, body) == files[name]
            for name, body in held.items()
        )

    def changes() -> list[tuple[Any, ...]]:
        with admin.connect() as conn:
            rows = conn.exec_driver_sql(
                """SELECT key_name, kind, sum(sealed)::int FROM key_change
                   WHERE operator_id = %s GROUP BY 1, 2 ORDER BY 1, 2""",
                (OPERATOR,),
            )
            return [tuple(row) for row in rows]

    # An installation from before: five files as they came, and one sealed.
    one, two, both = ring("one"), ring("two"), ring("two", "one", "two")
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        run("INSERT INTO operator (operator_id) VALUES (%s)", (OPERATOR,))
        for n, name in enumerate(names):
            body = one.seal_file(OPERATOR, name, files[name]) if n == 5 else files[name]
            run(
                """INSERT INTO evidence_file (operator_id, site_id, id, fingerprint,
                       media_type, size, body, actor_id)
                   VALUES (%(operator)s, %(site)s, %(id)s, %(print)s, 'image/jpeg',
                       %(size)s, %(body)s, %(actor)s)""",
                put(name, body),
            )
    before = facts()
    assert status(admin, OPERATOR) == {("file", "one"): 1, ("file", ""): 5}
    assert any(MARKER in body for body in stored().values())

    # A file that is not what was kept stops everything before it is sealed.
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE evidence_file SET body = body || 'x' WHERE id = %s", (names[0],)
        )
    try:
        reseal(admin, one, OPERATOR)
    except SystemExit as error:
        assert str(names[0]) in str(error) and "MARKER" not in str(error)
    else:
        raise AssertionError("A changed file got a seal")
    assert changes() == []
    with admin.begin() as conn:
        conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
        conn.exec_driver_sql(
            "UPDATE evidence_file SET body = %s WHERE id = %s",
            (files[names[0]], names[0]),
        )

    assert reseal(admin, one, OPERATOR) == (0, 5)
    assert status(admin, OPERATOR) == {("file", "one"): 6}
    backup = stored()
    assert opened(one, backup) and not any(MARKER in b for b in backup.values())

    # A new key, and the command dies during the fourth file.
    class Dying(PatientKeys):
        def seal_file(self, operator: UUID, file: UUID, content: bytes) -> bytes:
            if file == names[3]:
                raise Stopped
            return super().seal_file(operator, file, content)

    try:
        reseal(admin, Dying(operators=both.operators), OPERATOR)
    except Stopped:
        pass
    assert status(admin, OPERATOR) == {("file", "one"): 3, ("file", "two"): 3}
    # Meanwhile, everything opens with both keys, and new files use the new one.
    assert opened(both, stored())
    assert (reseal(admin, both, OPERATOR), reseal(admin, both, OPERATOR)) == (
        (0, 3), (0, 0),
    )  # fmt: skip
    assert status(admin, OPERATOR) == {("file", "two"): 6}
    assert changes() == [("one", "file", 5), ("two", "file", 6)]
    assert opened(two, stored()) and facts() == before

    # A backup from before the change needs the old key, and then moves again.
    with admin.begin() as conn:
        for name, body in backup.items():
            conn.exec_driver_sql(
                "UPDATE evidence_file SET body = %s WHERE id = %s", (body, name)
            )
    try:
        opened(two, stored())
    except PatientKeyError:
        pass
    else:
        raise AssertionError("An old backup opened without its key")
    try:
        reseal(admin, two, OPERATOR)
    except PatientKeyError:
        assert stored() == backup
    else:
        raise AssertionError("A file got a new seal without being opened")
    assert reseal(admin, both, OPERATOR) == (0, 6) and opened(two, stored())

    # Two sites, and two entities of one, can have a file with the same number.
    twins = {("site", 2): b"second", ("entity", 1): b"third"}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        for (kind, _), content in twins.items():
            run(
                """INSERT INTO evidence_file (operator_id, site_id, entity_id, id,
                       fingerprint, media_type, size, body, actor_id)
                   VALUES (%s, %s, %s, %s, %s, 'image/jpeg', %s, %s, %s)""",
                (
                    OPERATOR, uuid4() if kind == "site" else SITE,
                    uuid4() if kind == "entity" else None, names[2],
                    hashlib.sha256(content).hexdigest(), len(content),
                    one.seal_file(OPERATOR, names[2], content), uuid4(),
                ),
            )  # fmt: skip
    assert reseal(admin, both, OPERATOR) == (0, 2)
    with admin.connect() as conn:
        found = conn.exec_driver_sql(
            "SELECT body FROM evidence_file WHERE (operator_id, id) = (%s, %s)",
            (OPERATOR, names[2]),
        ).all()
    assert {two.open_file(OPERATOR, names[2], bytes(r.body)) for r in found} == {
        files[names[2]],
        *twins.values(),
    }
    assert status(admin, OPERATOR) == {("file", "two"): 8}

    # The table itself keeps the rest, and the service can do none of this.
    for engine, statement in (
        (admin, "UPDATE evidence_file SET body = 'open again'"),
        (admin, "UPDATE evidence_file SET fingerprint = repeat('0', 64)"),
        (admin, "UPDATE key_change SET sealed = 1"),
        (admin, "DELETE FROM key_change"),
        (runtime, "SELECT * FROM key_change"),
        (runtime, "UPDATE evidence_file SET body = body"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("SET LOCAL session_replication_role = replica")
        for table in ("evidence_file", "key_change"):
            run(f"DELETE FROM {table} WHERE operator_id = %s", (OPERATOR,))
        run("DELETE FROM operator WHERE operator_id = %s", (OPERATOR,))
    print("Verified new seals of old files, an interruption and an older backup.")
