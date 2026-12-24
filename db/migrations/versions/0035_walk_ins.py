"""Give a walk-in one session, also when its booking arrives later."""

from pathlib import Path

from alembic import op

revision = "0035"
down_revision = "0034"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("walk_in", "booking_match", "match_decision")


def upgrade() -> None:
    op.execute((FOLDER / "walkins" / "0035.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.walk_in IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE public.walk_in NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.walk_in) THEN
                RAISE EXCEPTION 'A walk-in was recorded. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TRIGGER matched_session ON public.care_session;
        DROP FUNCTION public.match_walk_ins(text[], uuid[], text[], uuid),
            public.walk_in_sessions(text[]);
        DROP TABLE public.match_decision, public.booking_match, public.walk_in;
        DROP FUNCTION public.check_walk_in(), public.check_booking_match(),
            public.check_match_decision(), public.check_matched_session(),
            public.require_manager();
    """)
