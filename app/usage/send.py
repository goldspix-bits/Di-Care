"""Send the reports that an administrator allowed.

Run it beside the application, with a database login of its own:

    python -m app.usage.send [--every SECONDS]

A copy that will run beside the original gets a new number first:

    python -m app.usage.send --renew
"""

import argparse
import os
import time

import httpx
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.release import RELEASE
from app.usage.contracts import UsageReport
from app.usage.policy import UsagePolicy, load


def send_due(
    engine: Engine, client: httpx.Client, policy: UsagePolicy, release: str = RELEASE
) -> int:
    """Give the number of reports that arrived. What fails waits for the next run."""
    with engine.begin() as conn:
        allowed: bool = conn.execute(
            text("SELECT public.usage_configured(:wanted)"), {"wanted": policy.wanted}
        ).scalar_one()
        if not allowed or policy.destination is None:
            return 0
        conn.execute(
            text("SELECT public.usage_prepare(:release, :kind)"),
            {"release": release, "kind": policy.deployment_type},
        )
    arrived = 0
    while True:
        with engine.begin() as conn:
            row = conn.execute(text("SELECT * FROM public.usage_next()")).mappings()
            report = row.one_or_none()
        if report is None:
            return arrived
        body = UsageReport(**{k: v for k, v in report.items() if k != "id"})
        try:
            answer = client.post(
                policy.destination, json=body.model_dump(mode="json", exclude_none=True)
            )
        except httpx.HTTPError:
            return arrived
        if not answer.is_success:
            return arrived
        with engine.begin() as conn:
            conn.execute(text("SELECT public.usage_sent(:id)"), {"id": report["id"]})
        arrived += 1


def client() -> httpx.Client:
    # No redirect may move a report to another address.
    return httpx.Client(
        timeout=10, follow_redirects=False, headers={"user-agent": "di-care"}
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.usage.send", description=__doc__)
    parser.add_argument("--every", type=int, help="Seconds between two runs")
    parser.add_argument("--renew", action="store_true", help="For a parallel copy")
    options = parser.parse_args()
    policy = load()
    engine = create_engine(os.environ["USAGE_DATABASE_URL"], pool_pre_ping=True)
    if options.renew:
        with engine.begin() as conn:
            print(conn.execute(text("SELECT public.usage_renew()")).scalar_one())
        return
    with client() as line:
        while True:
            try:
                print(f"{send_due(engine, line, policy)} reports sent.", flush=True)
            except SQLAlchemyError:
                if not options.every:
                    raise
                print("The database gave no answer.", flush=True)
            if not options.every:
                return
            time.sleep(max(60, options.every))


if __name__ == "__main__":
    main()
