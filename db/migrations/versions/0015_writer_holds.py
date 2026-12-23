"""Add durable loop holds and contact with the designated writer."""

from pathlib import Path

from alembic import op

revision = "0015"
down_revision = "0014"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "writer" / "0015.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in ("loop_hold", "writer_contact"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
    op.execute(f"""
        CREATE POLICY capture ON public.loop_hold FOR INSERT
            WITH CHECK ({SCOPE} AND {ACTOR} AND release_event_id IS NULL);
        CREATE POLICY report ON public.writer_contact FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE});
    """)


def downgrade() -> None:
    for table in ("loop_hold", "writer_contact"):
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    # Without these rows, a held or disconnected loop would look released.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.loop_hold)
                OR EXISTS (SELECT FROM public.writer_contact) THEN
                RAISE EXCEPTION 'Holds exist or a writer is designated. '
                    'Repair forward or restore a snapshot' USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER start_blocks ON public.care_session")
    for table in ("writer_contact", "loop_hold"):
        op.drop_table(table, schema="public")
    for function in ("check_start_blocks", "set_writer_lease", "check_hold_change"):
        op.execute(f"DROP FUNCTION public.{function}()")
