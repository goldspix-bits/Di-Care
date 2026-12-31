"""Keep the figures of every centre ready for the head office.

Run it beside the application, with the same login as the weekly job:

    python -m app.jobs.network [--every SECONDS] [--workers NUMBER]
"""

import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.identity.access import Access, PolicyUnavailable
from app.jobs.weekly import connect
from app.network.prepared import FORMAT, make


def due(access: Access) -> list[Any]:
    with access.engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT * FROM public.network_due(:issuer, :format)"),
                {"issuer": access.issuer, "format": FORMAT},
            )
        )


def make_due(access: Access, workers: int = 1) -> tuple[int, int]:
    """The number of places made now, and of places that have to wait."""
    with ThreadPoolExecutor(workers) as pool:
        made = list(pool.map(lambda place: _make(access, place), due(access)))
    return sum(made), len(made) - sum(made)


def _make(access: Access, place: Any) -> bool:
    where = (place.operator_id, place.site_id, place.entity_id)
    for account in place.accounts:
        try:
            for binding in access.held(account):
                scope = binding.scope
                if (scope.operator_id, scope.site_id, scope.entity_id) == where:
                    make(access, account, binding)
                    return True
        # One account or place must not stop the others. The next round tries again.
        except (PermissionError, PolicyUnavailable, SQLAlchemyError):
            continue
    return False


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.jobs.network", description=__doc__)
    parser.add_argument("--every", type=int, help="Seconds between two rounds")
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 9))
    given = parser.parse_args()
    access = connect()
    while True:
        try:
            made, waiting = make_due(access, given.workers)
            if made or waiting:
                print(f"{made} places made ready, {waiting} wait.", flush=True)
        except SQLAlchemyError:
            if not given.every:
                raise
            print("The database gave no answer.", flush=True)
        if not given.every:
            return
        time.sleep(max(15, given.every))


if __name__ == "__main__":
    main()
