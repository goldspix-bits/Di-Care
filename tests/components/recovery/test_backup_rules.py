"""What a backup has to notice and a restore has to bring back, without Docker."""

import copy
import io
import json
import os
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any

import pytest

from tools.recovery.archive import write_archive
from tools.recovery.stack import Refusal, RestoreFailed, Stack, backup, restore

KEY = bytes(range(32))
GROUP: dict[str, Any] = {
    "name": "support",
    "login": False,
    "inherit": True,
    "superuser": False,
    "bypassrls": False,
    "createrole": False,
    "createdb": False,
    "valid_until": None,
    "member_of": [],
}
MEMBER = {"role": "support", "admin": False, "inherit": False, "set": False}
LOGIN = {
    **GROUP,
    "name": "visitor",
    "login": True,
    "valid_until": "2026-01-01T00:00:00",
    "member_of": [MEMBER],
}
SECRETS = {"visitor": "it's synthetic"}
FACTS: dict[str, Any] = {
    "application": {
        "tables": {},
        "access": {"views": [0, "aa"]},
        "totals": {"access_in_force": {"A capture": "1"}},
    }
}


class Server(Stack):
    """The answers of a database server, without one."""

    def __init__(self, name: str, roles: Sequence[Mapping[str, Any]] = ()) -> None:
        super().__init__("none")
        self.name, self.roles = name, list(roles)
        self.scripts: list[str] = []

    def services(self) -> list[str]:
        return ["postgres"]

    def server(self) -> str:
        return self.name

    def tables(self) -> int:
        return 0

    def facts(self, at: str) -> dict[str, Any]:
        return FACTS

    def query(self, database: str, sql: str) -> list[Any]:
        return copy.deepcopy(self.roles)

    def dump(self, database: str) -> IO[bytes]:
        return io.BytesIO(database.encode())

    def load(self, database: str, dump: Path) -> None:
        assert dump.read_bytes() == database.encode()

    def _psql(self, database: str, script: str) -> str:
        self.scripts.append(script)
        return ""


def saved(folder: Path, *config: Path) -> Path:
    path = folder / "backup.dcb"
    backup(Server("source", [GROUP, LOGIN]), path, KEY, config)
    return path


def test_a_login_comes_back_with_its_end_and_its_limited_membership(
    tmp_path: Path,
) -> None:
    target = Server("target", [GROUP, LOGIN])
    report = restore(target, saved(tmp_path), KEY, SECRETS, tmp_path / "out")
    assert report["matches"] and report["not_recorded"] == []
    (script,) = target.scripts
    assert "VALID UNTIL '2026-01-01T00:00:00'" in script
    assert "TimeZone = 'UTC'" in script
    assert (
        'GRANT "support" TO "visitor" WITH ADMIN FALSE, INHERIT FALSE, SET FALSE;'
        in script
    )
    assert "PASSWORD 'it''s synthetic'" in script


@pytest.mark.parametrize(
    "change",
    [
        {"valid_until": None},
        {"member_of": [{**MEMBER, "set": True}]},
        {"member_of": [{**MEMBER, "inherit": True}]},
        {"member_of": [{**MEMBER, "admin": True}]},
    ],
)
def test_a_wider_login_is_a_difference(tmp_path: Path, change: dict[str, Any]) -> None:
    target = Server("target", [GROUP, {**LOGIN, **change}])
    with pytest.raises(RestoreFailed, match="roles"):
        restore(target, saved(tmp_path), KEY, SECRETS, tmp_path / "out")


def test_access_that_ends_during_the_backup_is_noticed(tmp_path: Path) -> None:
    source = Server("source", [GROUP, LOGIN])

    class Slow(io.BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            source.roles = [GROUP, {**LOGIN, "member_of": []}]
            return super().read(size)

    source.dump = lambda database: Slow(b"")  # type: ignore[method-assign]
    with pytest.raises(Refusal, match="roles"):
        backup(source, tmp_path / "backup.dcb", KEY)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("second", ["identity.json", "Identity.JSON", "report.json"])
def test_configuration_files_cannot_replace_each_other(
    tmp_path: Path, second: str
) -> None:
    files = []
    for n, name in enumerate(("identity.json", second)):
        (tmp_path / str(n)).mkdir()
        files.append(tmp_path / str(n) / name)
        files[-1].write_text(str(n))
    with pytest.raises(Refusal, match="name"):
        saved(tmp_path, *files)
    assert not (tmp_path / "backup.dcb").exists()


def test_the_configuration_comes_back_for_its_owner_only(tmp_path: Path) -> None:
    file = tmp_path / "care.json"
    file.write_bytes(b"{}")
    path, out = saved(tmp_path, file), tmp_path / "out"
    before = os.umask(0)
    try:
        restore(Server("target", [GROUP, LOGIN]), path, KEY, SECRETS, out)
    finally:
        os.umask(before)
    assert (out / "care.json").read_bytes() == b"{}"
    if os.name == "posix":
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
        for made in out.iterdir():
            assert stat.S_IMODE(made.stat().st_mode) == 0o600, made.name


def test_changed_configuration_is_not_restored(tmp_path: Path) -> None:
    path = tmp_path / "backup.dcb"
    manifest = {
        "format": 2, "taken_at": "x", "server": "source", "roles": [], "secrets": [],
        "config": {"care.json": "0" * 64}, "facts": FACTS,
    }  # fmt: skip
    entries = {
        "manifest.json": json.dumps(manifest).encode(),
        "config-care.json": b"{}",
        **{f"{n}.dump": d.encode() for n, d in Stack("none").databases.items()},
    }
    write_archive(path, KEY, {name: io.BytesIO(v) for name, v in entries.items()})
    target = Server("target")
    with pytest.raises(Refusal, match="care.json"):
        restore(target, path, KEY, {}, tmp_path / "out")
    assert target.scripts == [] and not (tmp_path / "out").exists()


def test_an_older_backup_says_what_it_does_not_know(tmp_path: Path) -> None:
    old = {k: v for k, v in LOGIN.items() if k != "valid_until"}
    old["member_of"] = ["support"]
    group = {k: v for k, v in GROUP.items() if k != "valid_until"}
    manifest = {
        "format": 1, "taken_at": "2026-01-01T00:00:00+00:00", "server": "source", "roles": [group, old],
        "secrets": ["visitor"], "config": ["care.json"],
        "facts": {"application": {"tables": {}, "access": {},
                                  "totals": {"access": {"A capture": "3"}}}},
    }  # fmt: skip
    entries = {
        "manifest.json": json.dumps(manifest).encode(),
        "config-care.json": b"{}",
        **{f"{n}.dump": d.encode() for n, d in Stack("none").databases.items()},
    }
    path = tmp_path / "backup.dcb"
    write_archive(path, KEY, {name: io.BytesIO(v) for name, v in entries.items()})
    # The server gives such a member every option.
    given = {"role": "support", "admin": False, "inherit": True, "set": True}
    target = Server(
        "target", [GROUP, {**LOGIN, "valid_until": None, "member_of": [given]}]
    )
    report = restore(target, path, KEY, SECRETS, tmp_path / "out")
    assert report["matches"]
    assert report["not_recorded"] == [
        "password_expiry",
        "membership_options",
        "application.access.views",
        "application.totals.access_in_force",
    ]
    assert (tmp_path / "out" / "care.json").read_bytes() == b"{}"
