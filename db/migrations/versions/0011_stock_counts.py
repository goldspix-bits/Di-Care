"""Add count snapshots with frozen movement membership and variance cases."""

from pathlib import Path

from alembic import op

revision = "0011"
down_revision = "0010"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = (
    "count_snapshot",
    "snapshot_movement",
    "count_line",
    "variance_case",
    "variance_reason",
)


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "counts" / "0011.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
        op.execute(
            f"CREATE POLICY capture ON public.{table} FOR INSERT "
            f"WITH CHECK ({SCOPE} AND {ACTOR})"
        )
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT "
            "EXECUTE FUNCTION public.reject_event_mutation()"
        )


def downgrade() -> None:
    op.execute("ALTER TABLE public.count_snapshot NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.count_snapshot) THEN
                RAISE EXCEPTION 'Counts exist. Repair forward or restore a snapshot'
                    USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    for table in reversed(TABLES):
        op.drop_table(table, schema="public")
    for function in (
        "check_variance_case",
        "check_count_line",
        "check_snapshot_movement",
        "check_count_snapshot",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
