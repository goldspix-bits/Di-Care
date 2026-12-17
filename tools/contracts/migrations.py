"""Allocate the next linear revision while holding the migration ownership lease."""

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]


def next_revision(config: Config) -> str:
    scripts = ScriptDirectory.from_config(config)
    revisions = list(reversed(list(scripts.walk_revisions())))
    previous = None
    for number, migration in enumerate(revisions, 1):
        if migration.revision != f"{number:04d}" or migration.down_revision != previous:
            raise ValueError("Migration revisions must form one consecutive chain")
        previous = migration.revision
    return f"{len(revisions) + 1:04d}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("message")
    options = parser.parse_args()
    config = Config(str(ROOT / "alembic.ini"))
    command.revision(config, message=options.message, rev_id=next_revision(config))


if __name__ == "__main__":
    main()
