"""Exercise upgrades in a disposable PostgreSQL database supplied via DATABASE_URL."""

import os

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def main() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    if engine.dialect.name != "postgresql" or inspect(engine).get_table_names():
        raise SystemExit("Expected an empty disposable PostgreSQL database")
    config = Config("alembic.ini")
    for start in ("base", "0001"):
        if start != "base":
            command.upgrade(config, start)
        command.upgrade(config, "head")
        with engine.connect() as conn:
            assert conn.execute(
                text("select version from contract_version")
            ).scalars().all() == [1]
        command.downgrade(config, "base")
    engine.dispose()


if __name__ == "__main__":
    main()
