"""Look at the installations that report, for the people who run the project.

Each person uses a database login of their own, in COLLECTOR_DATABASE_URL. The
database notes who looked and who changed something.
"""

import argparse
import os
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

SCHEMA = Path(__file__).with_name("schema.sql")
KINDS = {"managed": "Managed", "self_hosted": "Self-hosted"}


def table(head: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    cells = [[str(one) for one in row] for row in (head, *rows)]
    wide = [max(len(row[n]) for row in cells) for n in range(len(head))]
    return "\n".join(
        "  ".join(
            cell.ljust(size) for cell, size in zip(row, wide, strict=True)
        ).rstrip()
        for row in cells
    )


def overview(engine: Engine) -> str:
    with engine.begin() as conn:
        found = conn.execute(text("SELECT * FROM public.installations()")).all()
        weeks = conn.execute(text("SELECT * FROM public.weeks()")).all()
    named: dict[str, int] = {}
    for one in found:
        if one.organisation:
            named[one.organisation] = named.get(one.organisation, 0) + 1
    parts = [
        "Only installations that report are counted. How many never report is unknown."
    ]
    for kind, title in KINDS.items():
        rows = [
            (o.id, o.release, f"{o.first_seen:%Y-%m-%d}", f"{o.last_seen:%Y-%m-%d}",
             o.organisation or "not registered")
            for o in found if o.kind == kind
        ]  # fmt: skip
        parts.append(f"{title}: {len(rows)}")
        if rows:
            head = (
                "Installation",
                "Version",
                "First seen",
                "Last seen",
                "Organisation",
            )
            parts.append(table(head, rows))
    parts.append(f"Registered organisations: {len(named)}")
    if named:
        parts.append(table(("Organisation", "Installations"), sorted(named.items())))
    parts.append("Scans used, for each full week in UTC")
    parts.append(
        table(
            ("Week of", "Kind", "Use scans", "Reported", "Unknown"),
            [
                (w.week_start, KINDS[w.kind], w.using_scans, w.reported, w.unknown)
                for w in weeks
            ],
        )
    )
    return "\n\n".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.collector", description=__doc__)
    does = parser.add_subparsers(dest="does", required=True)
    does.add_parser(
        "prepare", help="Make the tables in an empty database, as its owner"
    )
    does.add_parser("show", help="Installations, organisations and weeks")
    register = does.add_parser(
        "register", help="Link an organisation that asked for it"
    )
    register.add_argument("organisation")
    register.add_argument("installation", type=UUID, nargs="+")
    forget = does.add_parser("forget", help="Delete all about an installation")
    forget.add_argument("installation", type=UUID)
    does.add_parser("expire", help="Delete single reports after 90 days")
    given = parser.parse_args()
    engine = create_engine(os.environ["COLLECTOR_DATABASE_URL"])
    try:
        print(run(engine, given))
    except DBAPIError as error:
        raise SystemExit(f"Not done: {str(error.orig).splitlines()[0]}") from None


def run(engine: Engine, given: argparse.Namespace) -> str:
    if given.does == "show":
        return overview(engine)
    with engine.begin() as conn:
        if given.does == "prepare":
            conn.exec_driver_sql(SCHEMA.read_text(encoding="utf-8").replace("%", "%%"))
            return "The tables are ready."
        if given.does == "register":
            conn.execute(
                text("SELECT public.register(:name, :ids)"),
                {"name": given.organisation, "ids": given.installation},
            )
            return f"{given.organisation} is registered."
        if given.does == "forget":
            gone: bool = conn.execute(
                text("SELECT public.forget(:id)"), {"id": given.installation}
            ).scalar_one()
            return (
                "Everything about it is deleted." if gone else "There is no such one."
            )
        count: int = conn.execute(text("SELECT public.expire()")).scalar_one()
        return f"{count} reports deleted."


if __name__ == "__main__":
    main()
