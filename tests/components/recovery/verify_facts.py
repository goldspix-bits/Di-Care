"""Check on PostgreSQL what a backup records about views, access and money."""

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from sqlalchemy import Engine

from tools.recovery.compare import differences, facts

A = "00000000-0000-0000-0000-000000000001"


def verify(admin: Engine, _: Engine) -> None:
    """Everything happens in one transaction that is taken back at the end."""
    with admin.connect() as conn:
        run = partial(conn.exec_driver_sql, execution_options={"no_parameters": True})
        run("SET LOCAL session_replication_role = replica")
        try:
            check(run)
        finally:
            conn.rollback()
    print("Verified what a backup records about views, access and money.")


def check(run: Callable[[str], Any]) -> None:
    def now() -> dict[str, Any]:
        return facts(
            lambda many: [[dict(row) for row in run(sql).mappings()] for sql in many],
            at,
        )

    at = datetime.now(UTC).isoformat()
    # A view that no longer asks who is reading shows everybody's stock.
    first = now()
    run("ALTER VIEW lot_availability SET (security_invoker = false)")
    assert differences(first, now()) == ["access.views"]
    run("ALTER VIEW lot_availability SET (security_invoker = true)")
    assert differences(first, now()) == []

    # A restore writes every rule again from its own text. That changes no rule.
    for rule in run("SELECT * FROM pg_policies WHERE schemaname = 'public'").mappings():
        using, check_ = rule["qual"], rule["with_check"]
        run(
            f"""ALTER POLICY "{rule["policyname"]}" ON "{rule["tablename"]}" """
            + (f"USING ({using}) " if using else "")
            + (f"WITH CHECK ({check_})" if check_ else "")
        )
    for view in (
        run("""SELECT relname, array_to_string(reloptions, ',') AS options,
            pg_get_viewdef(oid) AS body FROM pg_class
            WHERE relkind = 'v' AND relnamespace = 'public'::regnamespace""").mappings()
    ):
        options = f"WITH ({view['options']})" if view["options"] else ""
        run(
            f"""CREATE OR REPLACE VIEW "{view["relname"]}" {options} AS {view["body"]}"""
        )
    again = now()
    del first["access"]["policies"], again["access"]["policies"]
    assert differences(first, again) == []
    run("ALTER POLICY scoped_read ON care_session USING (true)")
    changed = now()
    del changed["access"]["policies"]
    assert differences(first, changed) == ["access.rules"]

    # Only access that holds at the moment of the backup counts.
    grant = """INSERT INTO assignment SELECT operator_id, gen_random_uuid(),
        principal_id, site_id, entity_id, 'drilled', model_version, {} FROM assignment
        WHERE operator_id = '{}' LIMIT 1"""
    for lasts in (
        "now() - interval '2 days', now() - interval '1 day'",
        "now() + interval '1 day', now() + interval '2 days'",
        "now() - interval '1 day', now() + interval '1 day'",
    ):
        run(grant.format(lasts, A))
    assert now()["totals"]["access_in_force"][f"{A} drilled"] == "1"

    # Nor does cover count once it has ended, or the grant that it came from.
    cover = """WITH held AS (
            INSERT INTO assignment SELECT operator_id, gen_random_uuid(),
                gen_random_uuid(), site_id, entity_id, 'covered', model_version,
                now() - interval '1 day', now() + interval '1 day'
            FROM assignment WHERE operator_id = '{0}' LIMIT 1 RETURNING *),
        stood AS (
            INSERT INTO assignment (operator_id, id, principal_id, site_id, entity_id,
                relation, model_version, starts_at, expires_at, delegated_from)
            SELECT operator_id, gen_random_uuid(), gen_random_uuid(), site_id, entity_id,
                'covers', model_version, starts_at, expires_at, id
            FROM held RETURNING *)
        INSERT INTO cover_grant (operator_id, assignment_id, delegate_id, starts_at, ends_at)
        SELECT operator_id, id, principal_id, starts_at, now() + interval '{1}' FROM stood"""
    for lasts in ("1 hour", "1 hour", "-1 hour"):
        run(cover.format(A, lasts))

    def covers() -> str | None:
        found: dict[str, str] = now()["totals"]["access_in_force"]
        return found.get(f"{A} covers")

    assert covers() == "2"
    run("""UPDATE assignment SET revoked_at = now() WHERE id = (
        SELECT a.delegated_from FROM assignment a JOIN cover_grant c
            ON (c.operator_id, c.assignment_id) = (a.operator_id, a.id)
        WHERE a.relation = 'covers' AND c.ends_at > now() LIMIT 1)""")
    assert covers() == "1"

    # Two currencies are never one sum.
    for currency in ("INR", "USD"):
        run(
            f"""INSERT INTO expense (operator_id, site_id, id, revision, source_ref,
                category, amount_minor, currency, evidence_ref, state, actor_id)
                SELECT operator_id, id, gen_random_uuid(), 1, 'W-{currency}',
                    'maintenance', 10000, '{currency}', 'bill', 'approved',
                    gen_random_uuid()
                FROM site WHERE operator_id = '{A}' LIMIT 1"""
        )
    # Other proofs have left expenses here, so only the difference is known.
    before, after = (
        found["totals"]["expenses_by_currency"] for found in (first, now())
    )
    assert {
        name: int(amount) - int(before.get(name, 0))
        for name, amount in after.items()
        if amount != before.get(name)
    } == {f"{A} approved INR": 10000, f"{A} approved USD": 10000}
