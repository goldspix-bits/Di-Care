"""Allocate the next linear revision while holding the migration ownership lease."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]


def openssh_environment() -> dict[str, str]:
    env = os.environ.copy()
    if sys.platform != "win32":
        return env
    if "PROGRAMDATA" not in env:
        import winreg

        # Windows OpenSSH exits with status 255 if the runner omits ProgramData.
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        ) as folders:
            env["PROGRAMDATA"] = str(winreg.QueryValueEx(folders, "Common AppData")[0])
    return env


def next_revision(config: Config) -> str:
    scripts = ScriptDirectory.from_config(config)
    revisions = list(reversed(list(scripts.walk_revisions())))
    previous = None
    for number, migration in enumerate(revisions, 1):
        if migration.revision != f"{number:04d}" or migration.down_revision != previous:
            raise ValueError("Migration revisions must form one consecutive chain")
        previous = migration.revision
    return f"{len(revisions) + 1:04d}"


def verify_lease(lease: Path, signature: Path, revision: str) -> None:
    payload = lease.read_bytes()
    subprocess.run(
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            os.environ["MIGRATION_ALLOWED_SIGNERS"],
            "-I",
            "migration-coordinator",
            "-n",
            "di-care-migration-v1",
            "-s",
            str(signature),
        ],
        input=payload,
        env=openssh_environment(),
        check=True,
    )
    claim = json.loads(payload)
    expected = {
        "base": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT
        ).strip(),
        "branch": subprocess.check_output(
            ["git", "symbolic-ref", "--short", "HEAD"], text=True, cwd=ROOT
        ).strip(),
        "revision": revision,
    }
    if any(claim.get(key) != value for key, value in expected.items()):
        raise ValueError("Lease scope differs from checkout or allocation")
    if not isinstance(claim.get("expires"), int) or claim["expires"] <= time.time():
        raise ValueError("Migration allocation lease expired")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("message")
    parser.add_argument("--lease", required=True, type=Path)
    parser.add_argument("--signature", required=True, type=Path)
    options = parser.parse_args()
    config = Config(str(ROOT / "alembic.ini"))
    lock = ROOT / "db/migrations/.allocation-lock"
    lock.mkdir()
    try:
        revision = next_revision(config)
        verify_lease(options.lease, options.signature, revision)
        command.revision(config, message=options.message, rev_id=revision)
    finally:
        lock.rmdir()


if __name__ == "__main__":
    main()
