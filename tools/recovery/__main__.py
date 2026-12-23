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


def main() -> None:
    parser = argparse.ArgumentParser(prog="tools.recovery")
    commands = parser.add_subparsers(dest="command", required=True)
    save, load = commands.add_parser("backup"), commands.add_parser("restore")
    for command in (save, load):
        command.add_argument("--project", required=True, help="Compose project")
        command.add_argument("--database", default=APPLICATION)
        command.add_argument("--file", required=True, type=Path)
        command.add_argument("--key-file", required=True, type=Path)
    save.add_argument("--config", action="append", default=[], type=Path)
    save.add_argument("--secret", action="append", default=[], help="Name only")
    load.add_argument("--secrets", required=True, type=Path, help="JSON object")
    load.add_argument("--output", required=True, type=Path)
    given = parser.parse_args()
    stack = Stack(given.project, given.database)
    try:
        key = read_key(given.key_file)
        if given.command == "backup":
            backup(stack, given.file, key, given.config, given.secret)
            print("Backup written and unchanged data confirmed.")
        else:
            secrets = json.loads(given.secrets.read_text(encoding="utf-8"))
            restore(stack, given.file, key, secrets, given.output)
            print("Restored. Every table, sequence and access rule matches.")
    except (ArchiveError, Refusal, RestoreFailed, OSError, ValueError) as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
