"""Make the report of the last complete week at every place.

Run it beside the application, with a database login of its own:

    python -m app.jobs.weekly [--every SECONDS]
"""

import argparse
import os
import time
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.identity.access import Access, FixedRoles, PolicyUnavailable
from app.identity.oidc import Settings
from app.identity.relationships import RelationshipPolicy
from app.reporting.digest.service import run_monday


def make_due(access: Access) -> tuple[int, int]:
    """The number of reports made now, and of places that have to wait."""
    with access.engine.connect() as conn:
        places = conn.execute(
            text("SELECT * FROM public.weekly_managers(:issuer)"),
            {"issuer": access.issuer},
        ).all()
    made = 0
    stuck, settled = set(), set()
    # Every manager of a place, one after the other, until one of them can do it.
    for place in places:
        where = (place.operator_id, place.site_id, place.entity_id)
        if where in settled:
            continue
        try:
            for binding in access.held(place.account):
                scope = binding.scope
                if (scope.operator_id, scope.site_id, scope.entity_id) == where:
                    if run_monday(access, place.account, binding):
                        made += 1
                    settled.add(where)
        # One place must not stop the others. The next round tries again.
        except (PermissionError, PolicyUnavailable, SQLAlchemyError):
            stuck.add(where)
    return made, len(stuck - settled)


def connect() -> Access:
    """The database and the access rules of this job, from its environment."""
    settings = Settings.model_validate_json(
        Path(os.environ["DI_CARE_IDENTITY_CONFIG"]).read_bytes()
    )
    if settings.assignments != "database":
        raise SystemExit('This job needs "assignments": "database"')
    policy = (
        RelationshipPolicy(settings.relationships)
        if settings.relationships
        else FixedRoles()
    )
    return Access(
        create_engine(os.environ["JOBS_DATABASE_URL"], pool_pre_ping=True),
        settings.issuer, (), policy,
        policy.model if isinstance(policy, RelationshipPolicy) else None,
        from_database=True,
    )  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.jobs.weekly", description=__doc__)
    parser.add_argument("--every", type=int, help="Seconds between two rounds")
    every = parser.parse_args().every
    access = connect()
    while True:
        try:
            made, waiting = make_due(access)
            if made or waiting:
                print(f"{made} reports made, {waiting} places wait.", flush=True)
        except SQLAlchemyError:
            if not every:
                raise
            print("The database gave no answer.", flush=True)
        if not every:
            return
        time.sleep(max(60, every))


if __name__ == "__main__":
    main()
