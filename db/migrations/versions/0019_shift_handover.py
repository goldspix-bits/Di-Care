"""Add shift checks and the owned tasks that are handed over."""

from pathlib import Path

from alembic import op

revision = "0019"
down_revision = "0018"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "handover" / "0019.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in ("shift_check", "handover_task"):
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
        "CREATE POLICY close_once ON public.handover_task FOR UPDATE "
        f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
    )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.shift_check, public.handover_task IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.shift_check NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.shift_check) THEN
                RAISE EXCEPTION 'Shift checks exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.handover_task, public.shift_check;
        DROP FUNCTION public.check_gap_owners(), public.check_task_change();
    """)
