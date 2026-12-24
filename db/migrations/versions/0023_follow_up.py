"""Add incidents, the bookings that they affected, and their follow-up."""

from pathlib import Path

from alembic import op

revision = "0023"
down_revision = "0022"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    op.execute((FOLDER / "followup" / "0023.sql").read_text(encoding="utf-8"))
    for table in ("incident", "incident_booking", "follow_up"):
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.incident IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.incident NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.incident) THEN
                RAISE EXCEPTION 'Incidents exist. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.follow_up, public.incident_booking, public.incident;
        DROP FUNCTION public.check_incident_booking(), public.check_follow_up(),
            public.check_follow_up_owner(), public.lock_booking(uuid, uuid, text, uuid),
            public.holds_relation(text);
    """)
