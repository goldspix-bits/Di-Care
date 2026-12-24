"""Add meters, readings, the site's release policy and authorised releases."""

from pathlib import Path

from alembic import op

revision = "0016"
down_revision = "0015"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = (
    "asset_meter",
    "loop_policy",
    "loop_check",
    "asset_reading",
    "release_evidence",
    "release_check",
)
# What the owner's fixed functions touch while row security is forced.
OWNER_NEEDS = {
    "asset_meter": ("SELECT",),
    "loop_policy": ("SELECT",),
    "loop_check": ("SELECT",),
    "asset_reading": ("SELECT",),
    "release_evidence": ("SELECT", "INSERT"),
    "release_check": ("SELECT", "INSERT"),
    "writer_contact": ("SELECT",),
    "step_up_proof": ("SELECT",),
    "loop_hold": ("SELECT", "UPDATE"),
    "centre_loop": ("SELECT", "UPDATE"),
}


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "readings" / "0016.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT "
            "EXECUTE FUNCTION public.reject_event_mutation()"
        )
    op.execute(
        "CREATE POLICY capture ON public.asset_reading FOR INSERT "
        f"WITH CHECK ({SCOPE} AND {ACTOR})"
    )
    op.execute("ALTER TABLE public.asset_fault ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.asset_fault FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        CREATE POLICY scoped_read ON public.asset_fault FOR SELECT USING ({SCOPE});
        CREATE POLICY capture ON public.asset_fault FOR INSERT
            WITH CHECK ({SCOPE} AND {ACTOR} AND return_event_id IS NULL);
        CREATE POLICY give_back ON public.asset_fault FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE});
    """)
    for table, commands in OWNER_NEEDS.items():
        owner = f"""current_user = pg_get_userbyid(
            (SELECT relowner FROM pg_class WHERE oid = 'public.{table}'::regclass))"""
        for command in commands:
            rule = "WITH CHECK" if command == "INSERT" else "USING"
            op.execute(
                f"CREATE POLICY owner_{command.lower()} ON public.{table} "
                f"FOR {command} {rule} ({owner})"
            )


def downgrade() -> None:
    for table in ("asset_reading", "release_evidence", "loop_policy", "asset_fault"):
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.asset_reading)
                OR EXISTS (SELECT FROM public.release_evidence)
                OR EXISTS (SELECT FROM public.asset_fault)
                OR EXISTS (SELECT FROM public.loop_policy) THEN
                RAISE EXCEPTION 'Readings exist, or faults, or an approved policy. '
                    'Repair forward or restore a snapshot' USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    op.execute("""DROP FUNCTION public.release_loop(
        uuid, uuid, bigint, integer, uuid[], uuid, text)""")
    for table, commands in OWNER_NEEDS.items():
        if table not in TABLES:
            for command in commands:
                op.execute(f"DROP POLICY owner_{command.lower()} ON public.{table}")
    op.execute("DROP TRIGGER start_station_fault ON public.care_session")
    for table in ("asset_fault", *reversed(TABLES)):
        op.drop_table(table, schema="public")
    for function in (
        "check_station_fault",
        "check_fault_change",
        "hold_on_reading",
        "judge_reading",
        "acting_for",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
    op.execute("DROP FUNCTION public.works_here(uuid)")
