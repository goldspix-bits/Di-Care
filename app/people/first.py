"""Name the first administrators of a place, who then manage everybody else.

Run once for each place, with the database login that provisions assignments:

    python -m app.people.first --operator ID --site ID [--entity ID] \\
        --issuer URL --account SUB --account SUB [--days 90]
"""

import argparse
import os
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, create_engine, text


class NotPossible(RuntimeError):
    pass


def name_first(
    engine: Engine,
    operator: UUID,
    site: UUID,
    entity: UUID | None,
    issuer: str,
    accounts: list[str],
    days: int,
) -> int:
    with engine.begin() as conn:
        return name_first_in(conn, operator, site, entity, issuer, accounts, days)


def name_first_in(
    conn: Connection,
    operator: UUID,
    site: UUID,
    entity: UUID | None,
    issuer: str,
    accounts: list[str],
    days: int,
) -> int:
    """Every grant needs two people, so fewer than two could never add anybody."""
    if len(set(accounts)) != len(accounts) or len(accounts) < 2:
        raise NotPossible("Name at least two different accounts")
    if not 1 <= days <= 366:
        raise NotPossible("Choose between 1 and 366 days")
    place = dict(operator=operator, site=site, entity=entity)
    # The same lock that the application takes for this place.
    for name, value in (
        ("operator_id", operator), ("site_id", site), ("entity_id", entity or "site"),
    ):  # fmt: skip
        conn.execute(
            text("SELECT set_config(:name, :value, true)"),
            {"name": f"care.{name}", "value": str(value)},
        )
    conn.execute(text("SELECT public.lock_people()"))
    held = conn.scalar(
        text("""
            SELECT count(*) FROM public.assignment
            WHERE (operator_id, site_id) = (:operator, :site)
              AND entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
              AND relation = 'admin' AND revoked_at IS NULL AND expires_at > now()"""),
        place,
    )
    if held:
        raise NotPossible("This place has administrators. They add others")
    for account in accounts:
        person = dict(operator=operator, issuer=issuer, account=account)
        conn.execute(
            text("""
                INSERT INTO public.principal (operator_id, id, issuer, subject)
                VALUES (:operator, :id, :issuer, :account)
                ON CONFLICT (operator_id, issuer, subject) DO NOTHING"""),
            {**person, "id": uuid4()},
        )
        taken = conn.scalar(
            text("""
                SELECT count(*) FROM public.assignment a
                JOIN public.principal p
                  ON (p.operator_id, p.id) = (a.operator_id, a.principal_id)
                WHERE (p.operator_id, p.issuer, p.subject)
                      = (:operator, :issuer, :account)
                  AND a.site_id = :site
                  AND a.entity_id IS NOT DISTINCT FROM CAST(:entity AS uuid)
                  AND a.revoked_at IS NULL AND a.expires_at > now()"""),
            {**place, **person},
        )
        if taken:
            raise NotPossible(f"{account} has another role here. End it first")
        conn.execute(
            text("""
                INSERT INTO public.assignment (operator_id, id, principal_id, site_id,
                    entity_id, relation, model_version, starts_at, expires_at)
                SELECT :operator, :id, p.id, :site, CAST(:entity AS uuid), 'admin',
                       'v1', now(), now() + make_interval(days => :days)
                FROM public.principal p
                WHERE (p.operator_id, p.issuer, p.subject)
                      = (:operator, :issuer, :account)"""),
            {**place, **person, "id": uuid4(), "days": days},
        )
    return len(accounts)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.people.first")
    parser.add_argument("--operator", type=UUID, required=True)
    parser.add_argument("--site", type=UUID, required=True)
    parser.add_argument("--entity", type=UUID)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--account", action="append", required=True)
    parser.add_argument("--days", type=int, default=90)
    given = parser.parse_args()
    try:
        named = name_first(
            create_engine(os.environ["DATABASE_URL"]), given.operator, given.site,
            given.entity, given.issuer, given.account, given.days,
        )  # fmt: skip
    except NotPossible as error:
        raise SystemExit(str(error)) from None
    print(f"{named} administrators are named for {given.days} days.")


if __name__ == "__main__":
    main()
