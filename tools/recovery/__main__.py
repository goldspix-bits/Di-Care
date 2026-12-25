"""python -m tools.recovery backup|restore. See README.md."""

import argparse
import json
import sys
from pathlib import Path

from tools.recovery.archive import ArchiveError
from tools.recovery.stack import (
    APPLICATION,
    Refusal,
    RestoreFailed,
    Stack,
    backup,
    restore,
)


def read_key(path: Path) -> bytes:
    try:
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        raise Refusal("The key file is missing or is not 64 hex digits") from exc


# The logins of an installation, and the line of its .env with the password.
LOGINS = {
    "keycloak": "KEYCLOAK_DB_PASSWORD",
    "di_care_app": "APP_DB_PASSWORD",
    "di_care_usage": "USAGE_DB_PASSWORD",
    "di_care_jobs": "JOBS_DB_PASSWORD",
}


def installed(folder: Path, project: str | None) -> tuple[Stack, dict[str, str]]:
    """An installation made with deploy/install, with the passwords it uses now."""
    lines = (folder / ".env").read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    stack = Stack(
        project or "di-care", owner="di_care_owner", folder=folder.resolve(),
        env_file=".env",
    )  # fmt: skip
    return stack, {n: values[line] for n, line in LOGINS.items() if line in values}


def main() -> None:
    parser = argparse.ArgumentParser(prog="tools.recovery")
    commands = parser.add_subparsers(dest="command", required=True)
    save, load = commands.add_parser("backup"), commands.add_parser("restore")
    for command in (save, load):
        command.add_argument("--project", help="Compose project")
        command.add_argument(
            "--installation", type=Path, help="Folder with compose.yaml and .env"
        )
        command.add_argument("--database", default=APPLICATION)
        command.add_argument("--file", required=True, type=Path)
        command.add_argument("--key-file", required=True, type=Path)
    save.add_argument("--config", action="append", default=[], type=Path)
    save.add_argument("--secret", action="append", default=[], help="Name only")
    load.add_argument("--secrets", type=Path, help="JSON object")
    load.add_argument("--output", required=True, type=Path)
    given = parser.parse_args()
    if not given.project and not given.installation:
        parser.error("Name a --project or the folder of an --installation")
    try:
        if given.installation:
            stack, passwords = installed(given.installation, given.project)
        else:
            stack, passwords = Stack(given.project, given.database), {}
        key = read_key(given.key_file)
        if given.command == "backup":
            backup(stack, given.file, key, given.config, given.secret)
            print("Backup written and unchanged data confirmed.")
        else:
            if given.secrets:
                passwords |= json.loads(given.secrets.read_text(encoding="utf-8"))
            restore(stack, given.file, key, passwords, given.output)
            print("Restored. Every table, sequence and access rule matches.")
    except (ArchiveError, Refusal, RestoreFailed, OSError, ValueError) as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
