"""Add enrolled devices, what they send after an outage, and leased jobs."""

from pathlib import Path

from alembic import op

revision = "0020"
down_revision = "0019"

TABLES = ("sync_device", "sync_result", "job_lease")
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "sync" / "0020.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
            CREATE POLICY next_step ON public.{table} FOR UPDATE
                USING ({SCOPE}) WITH CHECK ({SCOPE});
            CREATE TRIGGER next_step BEFORE UPDATE ON public.{table}
                FOR EACH ROW EXECUTE FUNCTION public.check_sync_change();
            CREATE TRIGGER kept BEFORE DELETE OR TRUNCATE ON public.{table}
                FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.sync_device, public.sync_result, public.job_lease
            IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.sync_device NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.job_lease NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.sync_device)
                OR EXISTS (SELECT FROM public.job_lease) THEN
                RAISE EXCEPTION 'Device records exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.sync_result, public.sync_device, public.job_lease;
        DROP FUNCTION public.check_sync_change(), public.covered_at(timestamptz);
    """)
