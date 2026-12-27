"""Back up one Compose project and restore it into another, empty one."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import IO, Any

from tools.recovery.archive import read_archive, write_archive
from tools.recovery.compare import comparable, differences, facts

ROOT = Path(__file__).resolve().parents[2]
APPLICATION, FORMAT = "di_care", 2
# What the first format did not keep about a login.
_ABSENT_IN_1 = ["password_expiry", "membership_options"]
# Login accounts and access relationships belong to the same moment.
PROVIDERS = {"identity": "keycloak", "relationships": "openfga"}
OWNER = "demo"

_ROLES = """SELECT r.rolname AS name, r.rolcanlogin AS login, r.rolinherit AS inherit,
        r.rolsuper AS superuser, r.rolbypassrls AS bypassrls,
        r.rolcreaterole AS createrole, r.rolcreatedb AS createdb,
        r.rolvaliduntil AT TIME ZONE 'UTC' AS valid_until,
        (SELECT coalesce(jsonb_agg(to_jsonb(one) ORDER BY one.role), '[]') FROM (
            SELECT g.rolname AS role, bool_or(m.admin_option) AS admin,
                   bool_or(m.inherit_option) AS inherit, bool_or(m.set_option) AS set
            FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
            WHERE m.member = r.oid GROUP BY g.rolname) AS one) AS member_of
    FROM pg_roles r WHERE r.rolname !~ '^pg_' AND r.rolname <> current_user ORDER BY 1"""
_TABLES = """SELECT count(*) AS tables FROM pg_tables
    WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"""


class Refusal(Exception):
    """Nothing was changed."""


class RestoreFailed(Exception):
    """Discard the destination. The source and the backup are unaffected."""


def check_manifest(manifest: Mapping[str, Any], secrets: Mapping[str, str]) -> None:
    for role in manifest["roles"]:
        if role["superuser"] or role["bypassrls"] or role["createrole"]:
            raise Refusal(f"Login {role['name']} could ignore the access rules")
    missing = [name for name in manifest["secrets"] if not secrets.get(name)]
    if missing:
        raise Refusal("Missing secrets: " + ", ".join(missing))


def check_destination(
    manifest: Mapping[str, Any], server: str, services: Sequence[str], tables: int
) -> None:
    if server == manifest["server"]:
        raise Refusal("The destination is the server that was backed up")
    if list(services) != ["postgres"]:
        raise Refusal("Start only postgres in the destination")
    if tables:
        raise Refusal("The destination already holds data")


def _private(path: Path, content: bytes) -> None:
    """Only its owner may read it, from the first byte on."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as file:
        file.write(content)


def _as_first_format(roles: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **{key: value for key, value in role.items() if key != "valid_until"},
            "member_of": [group["role"] for group in role["member_of"]],
        }
        for role in roles
    ]


class _Output(io.RawIOBase):
    """A command's output. A failed command must not look like a short file."""

    def __init__(self, command: Sequence[str], folder: Path) -> None:
        self._process = subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE)

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1, /) -> bytes:
        assert self._process.stdout
        piece = self._process.stdout.read(size)
        if not piece and self._process.wait() != 0:
            raise RestoreFailed("A database could not be exported")
        return piece


class Stack:
    def __init__(
        self,
        project: str,
        application: str = APPLICATION,
        owner: str = OWNER,
        folder: Path = ROOT,
        env_file: str = ".env.example",
    ) -> None:
        self.databases = {"application": application, **PROVIDERS}
        self.owner, self._folder = owner, folder
        self._compose = (
            "docker", "compose", "--env-file", env_file, "-p", project,
        )  # fmt: skip

    def _postgres(self, *command: str) -> tuple[str, ...]:
        return (*self._compose, "exec", "-T", "postgres", *command)

    def _psql(self, database: str, script: str) -> str:
        done = subprocess.run(
            self._postgres(
                "psql",
                "-XqAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                self.owner,
                "-d",
                database,
            ),
            cwd=self._folder,
            input=script.encode(),
            capture_output=True,
        )
        if done.returncode:
            # The script can hold a password. Show only what the server said.
            raise RestoreFailed(done.stderr.decode(errors="replace").strip()[:500])
        return done.stdout.decode()

    def queries(self, database: str, statements: Sequence[str]) -> list[list[Any]]:
        """Run every statement in one session. Each answers with one line."""
        found = self._psql(
            database,
            "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
            + "".join(
                f"SELECT coalesce(jsonb_agg(q), '[]') FROM ({sql}) AS q;\n"
                for sql in statements
            )
            + "COMMIT;",
        ).splitlines()
        if len(found) != len(statements):
            raise RestoreFailed("A comparison is incomplete")
        return [json.loads(line) for line in found]

    def query(self, database: str, sql: str) -> list[Any]:
        return self.queries(database, [sql])[0]

    def services(self) -> list[str]:
        listed = subprocess.run(
            (*self._compose, "ps", "--services", "--status", "running"),
            cwd=self._folder,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return sorted(listed.split())

    def server(self) -> str:
        (row,) = self.query(
            "postgres",
            "SELECT system_identifier::text AS id FROM pg_control_system()",
        )
        return str(row["id"])

    def tables(self) -> int:
        return sum(
            self.query(database, _TABLES)[0]["tables"]
            for database in self.databases.values()
        )

    def facts(self, at: str) -> dict[str, Any]:
        return {
            name: facts(partial(self.queries, database), at)
            for name, database in self.databases.items()
        }

    def dump(self, database: str) -> IO[bytes]:
        return _Output(  # type: ignore[return-value]
            self._postgres("pg_dump", "-U", self.owner, "-Fc", database), self._folder
        )

    def load(self, database: str, dump: Path) -> None:
        with dump.open("rb") as file:
            done = subprocess.run(
                self._postgres(
                    "pg_restore", "-U", self.owner, "--exit-on-error",
                    "--single-transaction", "-d", database,
                ),
                cwd=self._folder,
                stdin=file,
                capture_output=True,
            )  # fmt: skip
        if done.returncode:
            raise RestoreFailed(done.stderr.decode(errors="replace").strip()[:500])

    def add_roles(
        self, roles: Sequence[Mapping[str, Any]], secrets: Mapping[str, str]
    ) -> None:
        def quoted(value: str, mark: str) -> str:
            return mark + value.replace(mark, mark * 2) + mark

        lines = [
            "BEGIN;",
            "SET LOCAL standard_conforming_strings = on;",
            "SET LOCAL TimeZone = 'UTC';",
        ]
        for role in roles:
            options = [
                word if role[key] else "NO" + word
                for key, word in (
                    ("login", "LOGIN"),
                    ("inherit", "INHERIT"),
                    ("createdb", "CREATEDB"),
                )
            ]
            if role["login"]:
                options.append("PASSWORD " + quoted(secrets[role["name"]], "'"))
            if role.get("valid_until"):
                options.append("VALID UNTIL " + quoted(role["valid_until"], "'"))
            name = quoted(role["name"], '"')
            lines.append(
                f"CREATE ROLE {name} NOSUPERUSER NOBYPASSRLS NOCREATEROLE"
                f" {' '.join(options)};"
            )
        for role in roles:
            for group in role["member_of"]:
                # The first format has only the name.
                given = {"role": group} if isinstance(group, str) else group
                options = [
                    f"{key.upper()} {'TRUE' if given[key] else 'FALSE'}"
                    for key in ("admin", "inherit", "set")
                    if key in given
                ]
                lines.append(
                    f"GRANT {quoted(given['role'], chr(34))}"
                    f" TO {quoted(role['name'], chr(34))}"
                    + (f" WITH {', '.join(options)};" if options else ";")
                )
        self._psql("postgres", "\n".join([*lines, "COMMIT;"]))


def backup(
    source: Stack,
    path: Path,
    key: bytes,
    config: Sequence[Path] = (),
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Write one encrypted file. Secrets are listed by name, never by value."""
    if source.services() != ["postgres"]:
        raise Refusal("Stop every service except postgres, so that nothing changes")
    # The report is written beside them.
    names = ["report.json", *(file.name.lower() for file in config)]
    if len(set(names)) != len(names):
        raise Refusal("Each configuration file needs a name of its own")
    contents = {file.name: file.read_bytes() for file in config}
    roles = source.query("postgres", _ROLES)
    required = sorted({r["name"] for r in roles if r["login"]} | set(secrets))
    taken_at = datetime.now(UTC).isoformat()
    before = source.facts(taken_at)
    manifest = {
        "format": FORMAT,
        "taken_at": taken_at,
        "server": source.server(),
        "roles": roles,
        "secrets": required,
        "config": {
            name: hashlib.sha256(content).hexdigest()
            for name, content in contents.items()
        },
        "facts": before,
    }
    check_manifest(manifest, {name: "present" for name in required})
    entries: dict[str, IO[bytes]] = {
        "manifest.json": io.BytesIO(json.dumps(manifest).encode())
    }
    for name, content in contents.items():
        entries["config-" + name] = io.BytesIO(content)
    for name, database in source.databases.items():
        entries[name + ".dump"] = source.dump(database)
    write_archive(path, key, entries)
    # Rights and memberships of the logins can change as well.
    if changed := differences(
        {"facts": before, "roles": roles},
        {"facts": source.facts(taken_at), "roles": source.query("postgres", _ROLES)},
    ):
        path.unlink()
        raise Refusal("Data changed during the backup: " + ", ".join(changed[:5]))
    return manifest


def restore(
    target: Stack, path: Path, key: bytes, secrets: Mapping[str, str], output: Path
) -> dict[str, Any]:
    """Restore into an empty project, compare every fact and write the report."""
    if output.exists():
        raise Refusal("The output folder already exists")
    work = Path(tempfile.mkdtemp(prefix="di-care-restore-"))
    try:
        opened = work / "opened"
        read_archive(path, key, opened)
        manifest = json.loads((opened / "manifest.json").read_text(encoding="utf-8"))
        if manifest["format"] not in (1, FORMAT):
            raise Refusal("This version cannot restore the backup")
        first = manifest["format"] == 1
        config = {
            name: (opened / ("config-" + name)).read_bytes()
            for name in manifest["config"]
        }
        for name, content in config.items():
            digest = hashlib.sha256(content).hexdigest()
            if not first and digest != manifest["config"][name]:
                raise Refusal(f"The configuration file {name} is not the saved one")
        check_manifest(manifest, secrets)
        check_destination(manifest, target.server(), target.services(), target.tables())
        target.add_roles(manifest["roles"], secrets)
        for name, database in target.databases.items():
            target.load(database, opened / (name + ".dump"))
        found = target.facts(manifest["taken_at"])
        expected, actual, skipped = comparable(manifest["facts"], found)
        roles = target.query("postgres", _ROLES)
        changed = differences(
            {"facts": expected, "roles": manifest["roles"]},
            {"facts": actual, "roles": _as_first_format(roles) if first else roles},
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.mkdir(mode=0o700)
        for name, content in config.items():
            _private(output / name, content)
        report = {
            "taken_at": manifest["taken_at"],
            "restored_at": datetime.now(UTC).isoformat(),
            "matches": not changed,
            "differences": changed,
            "not_recorded": [*(_ABSENT_IN_1 if first else []), *skipped],
            "tables": {name: len(part["tables"]) for name, part in found.items()},
            "totals": found["application"]["totals"],
        }
        _private(output / "report.json", (json.dumps(report, indent=2) + "\n").encode())
    finally:
        # The opened backup is readable. Never leave it behind.
        shutil.rmtree(work, ignore_errors=True)
    if changed:
        raise RestoreFailed("The restored data differs: " + ", ".join(changed[:5]))
    return report
