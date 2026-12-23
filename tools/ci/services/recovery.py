"""Back up a running stack, restore it into a second one and use the result."""

import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import httpx

from tools.ci.services.environment import verify_oidc
from tools.recovery.archive import ArchiveError
from tools.recovery.compare import differences
from tools.recovery.stack import Refusal, Stack, backup, restore

ROOT = Path(__file__).resolve().parents[3]
REALM = ROOT / "tools/seed/di-care-demo-realm.json"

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
    everyone = conn.scalar(text("SELECT count(DISTINCT operator_id) FROM observation"))
    assert everyone == 2, everyone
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


def compose(project: str, *args: str, script: str | None = None) -> str:
    print(f"> [{project}] " + " ".join(args)[:120], flush=True)
    return subprocess.run(
        ("docker", "compose", "--env-file", ".env.example", "-p", project, *args),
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


def verify(project: str, database: str) -> None:
    """Leaves the source with only its database running."""
    target = "di-care-restore-" + secrets.token_hex(6)
    key = secrets.token_bytes(32)
    source, copy = Stack(project, database), Stack(target)
    try:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            file = folder / "backup.dcb"
            refused(Refusal, backup, source, file, key)
            compose(project, "stop", "api", "worker", "oidc", "openfga")
            manifest = backup(source, file, key, [REALM], ["signing-key"])
            supplied = {name: secrets.token_hex(24) for name in manifest["secrets"]}
            assert "scope_reader" in supplied

            compose(target, "up", "--wait", "--wait-timeout", "120", "postgres")
            fewer = {k: v for k, v in supplied.items() if k != "signing-key"}
            out = folder / "restored"
            refused(Refusal, restore, copy, file, key, fewer, out)
            refused(ArchiveError, restore, copy, file, bytes(32), supplied, out)
            refused(Refusal, restore, source, file, key, supplied, out)
            assert copy.tables() == 0 and not out.exists()

            report = restore(copy, file, key, supplied, out)
            assert report["matches"] and report["tables"]["application"] > 40
            assert (out / REALM.name).read_bytes() == REALM.read_bytes()
            assert json.loads((out / "report.json").read_text()) == report
            refused(Refusal, restore, copy, file, key, supplied, folder / "again")
        # The source is exactly as it was.
        assert differences(manifest["facts"], source.facts()) == []

        compose(target, "up", "--build", "--wait", "--wait-timeout", "180", "api")
        ports = {
            service: compose(target, "port", service, str(port)).strip()
            for service, port in (("api", 8000), ("oidc", 8080))
        }
        with httpx.Client(timeout=15, trust_env=False) as client:
            client.get(f"http://{ports['api']}/ready").raise_for_status()
        verify_oidc(f"http://{ports['oidc']}")
        script = f"PASSWORD = {supplied['scope_reader']!r}\n" + CHECK
        print(compose(target, "exec", "-T", "api", "python", "-", script=script))

        # The comparison itself must notice one changed row, right or number.
        before = copy.facts()
        for sql, changed in (
            ("REVOKE SELECT ON site FROM scope_reader", "access.table_grants"),
            ("ALTER TABLE site NO FORCE ROW LEVEL SECURITY", "access.row_security"),
            ("SELECT nextval('event_audit_audit_id_seq')", "sequences"),
            ("UPDATE site SET timezone='Asia/Dhaka' WHERE operator_id IN"
             " (SELECT operator_id FROM site LIMIT 1)", "tables.public.site"),
        ):  # fmt: skip
            compose(target, "exec", "-T", "postgres", "psql", "-U", "demo", "-d",
                    "di_care", "-v", "ON_ERROR_STOP=1", "-qc", sql)  # fmt: skip
            after = copy.facts()
            found = differences(before, after)
            assert len(found) == 1 and changed in found[0], (changed, found)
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
