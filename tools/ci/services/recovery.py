"""Back up a running stack, restore it into a second one and use the result."""

import json
import os
import secrets
import subprocess
import tempfile
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Any

from tools.recovery.archive import ArchiveError
from tools.recovery.compare import differences
from tools.recovery.stack import Refusal, Stack, backup, restore

ROOT = Path(__file__).resolve().parents[3]
REALM = ROOT / "tools/seed/di-care-demo-realm.json"
# The restored copy gets a network without a way out.
ISOLATED = ("-f", "compose.yaml", "-f", "compose.isolated.yaml")
A = "00000000-0000-0000-0000-000000000001"
ROWS, TOTALS, ACCESS = (f"application.{p}." for p in ("tables", "totals", "access"))

# A database, a statement that changes one thing, and the facts that must differ.
CHANGES = (
    ("di_care", "REVOKE SELECT ON site FROM scope_reader", ACCESS + "table_grants"),
    ("di_care", "ALTER TABLE site NO FORCE ROW LEVEL SECURITY",
     ACCESS + "row_security"),
    ("di_care", "ALTER VIEW lot_availability SET (security_invoker = false)",
     ACCESS + "views"),
    ("di_care", "SELECT nextval('event_audit_audit_id_seq')",
     "application.sequences.public.event_audit_audit_id_seq"),
    ("di_care", "UPDATE site SET timezone='Asia/Dhaka' WHERE operator_id IN"
     " (SELECT operator_id FROM site LIMIT 1)", ROWS + "public.site"),
    # A person gets another role, and with it another access binding.
    ("di_care", "UPDATE assignment SET relation='drilled' WHERE (operator_id, id) IN"
     " (SELECT operator_id, id FROM assignment WHERE revoked_at IS NULL"
     " AND starts_at <= now() AND now() < expires_at"
     f" AND operator_id='{A}' AND relation='capture' LIMIT 1)",
     ROWS + "public.assignment", ROWS + "public.policy_binding", TOTALS + f"access_in_force.{A} capture",
     TOTALS + f"access_in_force.{A} drilled"),
    # Somebody writes to the stock ledger past every rule.
    ("di_care", "SET session_replication_role = replica;"
     " INSERT INTO stock_movement (operator_id, site_id, line, kind, lot_id,"
     " qty_signed, source_ref, actor_id) SELECT operator_id, id, 1, 'receipt',"
     " gen_random_uuid(), 1, gen_random_uuid(), gen_random_uuid() FROM site"
     f" WHERE operator_id='{A}' LIMIT 1",
     ROWS + "public.stock_movement", TOTALS + f"stock.{A} receipt"),
    # A relationship is lost.
    ("openfga", "DELETE FROM tuple WHERE ctid IN (SELECT ctid FROM tuple LIMIT 1)",
     "relationships.tables.public.tuple"),
    # The login service gets another signing key.
    ("keycloak", "UPDATE component_config SET value='other' WHERE id IN"
     " (SELECT id FROM component_config WHERE name='privateKey' LIMIT 1)",
     "identity.tables.public.component_config"),
)  # fmt: skip

# Runs beside the restored login service, which only believes its own address.
LOGIN = """
import types
stack = types.ModuleType("stack")
stack.__file__ = "/app/tools/ci/services/environment.py"
exec(compile(SOURCE, "environment.py", "exec"), stack.__dict__)
stack.verify_oidc("http://127.0.0.1:8080")
"""

# Runs in the restored API container, with the login that the application uses.
CHECK = """
import os
from uuid import UUID
import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from app.identity.scope import Scope, scoped_transaction

A, B, SITE, X, GRANT, EXPIRED = (UUID(int=i) for i in (1, 2, 3, 5, 7, 9))
AVERY, BLAIR = (UUID(f"6eab261a-6fc6-4779-bd00-00000000000{n}") for n in (1, 2))
owner = create_engine(os.environ["DATABASE_URL"])
runtime = create_engine(
    make_url(os.environ["DATABASE_URL"]).set(username="scope_reader", password=PASSWORD)
)
with owner.begin() as conn:
    everyone = conn.scalars(text("SELECT DISTINCT operator_id FROM observation")).all()
    assert {A, B} <= set(everyone), everyone
with runtime.connect() as conn:
    assert conn.scalar(text("SELECT count(*) FROM observation")) == 0
for scope in (Scope(A, AVERY, SITE, X, GRANT), Scope(B, BLAIR, SITE, X, GRANT)):
    with scoped_transaction(runtime, scope) as conn:
        seen = conn.scalars(text("SELECT DISTINCT operator_id FROM observation")).all()
        assert seen == [scope.operator_id], seen
try:
    with scoped_transaction(runtime, Scope(A, BLAIR, SITE, X, EXPIRED)):
        raise SystemExit("An expired assignment works after the restore")
except PermissionError:
    pass
# The audit goes on after its last number instead of using one again.
with owner.connect() as conn:
    last = conn.scalar(text("SELECT coalesce(max(audit_id), 0) FROM event_audit"))
    following = conn.scalar(
        text('''INSERT INTO event_audit (operator_id, site_id, entity_id, actor_id,
                    command_key, action, decision)
                VALUES (:a, :s, :x, :p, :p, 'read', 'denied') RETURNING audit_id'''),
        dict(a=A, s=SITE, x=X, p=AVERY),
    )
    conn.rollback()
    assert following > last
# The relationship service answers from the restored store.
fga, answered = os.environ["OPENFGA_URL"], 0
with httpx.Client(base_url=fga, timeout=10) as client:
    for store in client.get("/stores").raise_for_status().json()["stores"]:
        path = f"/stores/{store['id']}"
        for row in client.post(path + "/read", json={}).raise_for_status().json()["tuples"]:
            for user, expected in ((row["key"]["user"], True), ("user:nobody", False)):
                key = {**row["key"], "user": user}
                key.pop("condition", None)
                reply = client.post(path + "/check", json={"tuple_key": key})
                assert reply.raise_for_status().json().get("allowed", False) is expected, key
                answered += 1
assert answered, "No relationship was restored"
print(f"Verified restored access: 2 operators, {answered} relationship answers.")
"""


# A login that has ended, and may not take on the rights of its group.
LIMITED = """
CREATE ROLE drill_group NOLOGIN;
CREATE ROLE drill_visitor LOGIN PASSWORD 'unused' VALID UNTIL '2026-01-01 00:00:00+00';
GRANT drill_group TO drill_visitor WITH ADMIN FALSE, INHERIT FALSE, SET FALSE;
"""
KEPT = """SELECT pg_has_role('drill_visitor', 'drill_group', 'SET') AS may_set,
    pg_has_role('drill_visitor', 'drill_group', 'USAGE') AS inherits,
    pg_has_role('drill_visitor', 'drill_group', 'MEMBER') AS member,
    rolvaliduntil < now() AS ended FROM pg_roles WHERE rolname = 'drill_visitor'"""


def compose(
    project: str, *args: str, script: str | None = None, files: Sequence[str] = ()
) -> str:
    print(f"> [{project}] " + " ".join(args)[:120], flush=True)
    return subprocess.run(
        (
            "docker",
            "compose",
            "--env-file",
            ".env.example",
            *files,
            "-p",
            project,
            *args,
        ),
        cwd=ROOT,
        env={**os.environ, "DI_CARE_API_PORT": "0", "DI_CARE_OIDC_PORT": "0"},
        check=True,
        text=True,
        input=script,
        stdout=subprocess.PIPE,
    ).stdout


def refused(kind: type[Exception], call: object, *args: object) -> None:
    assert callable(call)
    try:
        call(*args)
    except kind as error:
        print(f"Refused as expected: {error}")
        return
    raise AssertionError(f"Expected {kind.__name__}")


def docker(*args: str, script: str | None = None) -> str:
    return subprocess.run(
        ("docker", *args), check=True, text=True, input=script, stdout=subprocess.PIPE
    ).stdout


def view(project: str, database: str) -> dict[str, Any]:
    script = (ROOT / "tools/ci/services/view.py").read_text(encoding="utf-8")
    found: dict[str, Any] = json.loads(
        compose(
            project, "exec", "-T", "-e", f"DATABASE={database}", "api", "python", "-",
            script=script,
        )
    )  # fmt: skip
    return found


def verify_isolated(project: str) -> None:
    """Every container, also a stopped one, is on the one closed network."""
    network = f"{project}_default"
    internal = docker("network", "inspect", "-f", "{{.Internal}}", network)
    assert internal.strip() == "true"
    containers = compose(project, "ps", "--all", "--quiet").split()
    assert len(containers) >= 5
    for container in containers:
        joined = docker(
            "inspect", "-f", "{{json .NetworkSettings.Networks}}", container
        )
        assert list(json.loads(joined)) == [network], joined


def verify_login(project: str) -> None:
    oidc = compose(project, "ps", "--quiet", "oidc").strip()
    code = (ROOT / "tools/ci/services/environment.py").read_text(encoding="utf-8")
    script = f"SOURCE = {code!r}\n" + LOGIN
    beside = ("--network", f"container:{oidc}", f"{project}-api", "python", "-")
    print(docker("run", "--rm", "-i", *beside, script=script))


def verify(project: str, database: str) -> None:
    """Leaves the source with only its database running."""
    target = "di-care-restore-" + secrets.token_hex(6)
    key = secrets.token_bytes(32)
    source, copy = Stack(project, database), Stack(target)
    there = partial(compose, target, files=ISOLATED)
    try:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            file = folder / "backup.dcb"
            refused(Refusal, backup, source, file, key)
            original = view(project, database)
            # Without a way out here, its absence in the copy would prove nothing.
            assert original.pop("outside")["way_out"]
            compose(project, "stop", "api", "worker", "oidc", "openfga")
            source._psql("postgres", LIMITED)
            manifest = backup(source, file, key, [REALM], ["signing-key"])
            supplied = {name: secrets.token_hex(24) for name in manifest["secrets"]}
            assert "scope_reader" in supplied

            there("up", "--wait", "--wait-timeout", "120", "postgres")
            fewer = {k: v for k, v in supplied.items() if k != "signing-key"}
            out = folder / "restored"
            refused(Refusal, restore, copy, file, key, fewer, out)
            refused(ArchiveError, restore, copy, file, bytes(32), supplied, out)
            refused(Refusal, restore, source, file, key, supplied, out)
            assert copy.tables() == 0 and not out.exists()

            report = restore(copy, file, key, supplied, out)
            assert report["matches"] and report["tables"]["application"] > 40
            (kept,) = copy.query("postgres", KEPT)
            assert kept == dict(may_set=False, inherits=False, member=True, ended=True)
            assert (out / REALM.name).read_bytes() == REALM.read_bytes()
            assert json.loads((out / "report.json").read_text()) == report
            refused(Refusal, restore, copy, file, key, supplied, folder / "again")
        # The source is exactly as it was.
        assert differences(manifest["facts"], source.facts(manifest["taken_at"])) == []
        source._psql("postgres", "DROP ROLE drill_visitor; DROP ROLE drill_group;")

        # Ready means that each service reached the database, login and access rules.
        there("up", "--build", "--wait", "--wait-timeout", "180", "api", "worker")
        verify_isolated(target)
        verify_login(target)
        # Both operators see their own rows exactly as before, and the login service
        # signs with the same keys.
        restored = view(target, "di_care")
        assert restored.pop("outside") == {"way_out": False, "answer": "ENETUNREACH"}
        assert differences(original, restored) == []
        print("Verified the same view for both operators in a copy without a way out.")
        script = f"PASSWORD = {supplied['scope_reader']!r}\n" + CHECK
        print(compose(target, "exec", "-T", "api", "python", "-", script=script))

        # The comparison itself must notice one changed row, right, key or number.
        taken_at = manifest["taken_at"]
        before = copy.facts(taken_at)
        for name, sql, *changed in CHANGES:
            compose(target, "exec", "-T", "postgres", "psql", "-U", "demo", "-d",
                    name, "-v", "ON_ERROR_STOP=1", "-qc", sql)  # fmt: skip
            after = copy.facts(taken_at)
            found = differences(before, after)
            assert found == sorted(changed), (changed, found)
            before = after
    finally:
        compose(target, "down", "--volumes", "--remove-orphans", "--rmi", "local")
    print("Verified backup, refusals and a working restore in a second stack.")


SEED = """
import os, secrets, types, sys
import httpx
from sqlalchemy import create_engine
identity = types.ModuleType("tools.ci.services.identity")
exec(compile(SOURCE, "identity.py", "exec"), identity.__dict__)
from app.identity.sync import create_store, synchronize
engine = create_engine(os.environ["DATABASE_URL"])
with engine.begin() as conn:
    conn.exec_driver_sql("CREATE ROLE scope_reader LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'unused'")
    identity.seed(conn)
with httpx.Client(timeout=10) as client:
    synchronize(engine, client, create_store(client, os.environ["OPENFGA_URL"], "recovery"))
"""


def main() -> None:
    """A quick run on a small stack of its own."""
    project = "di-care-source-" + secrets.token_hex(6)
    try:
        compose(project, "up", "--build", "--wait", "--wait-timeout", "240")
        code = (ROOT / "tools/ci/services/identity.py").read_text(encoding="utf-8")
        compose(
            project,
            "exec",
            "-T",
            "api",
            "python",
            "-",
            script=f"SOURCE = {code!r}\n" + SEED,
        )
        verify(project, "di_care")
    finally:
        compose(project, "down", "--volumes", "--remove-orphans", "--rmi", "local")


if __name__ == "__main__":
    main()
