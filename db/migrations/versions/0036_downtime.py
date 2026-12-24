"""Enter treatments that went on without a connection, after they ended."""

from pathlib import Path

from alembic import op

revision = "0036"
down_revision = "0035"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("downtime_entry", "downtime_review")
STARTS = {
    "start_blocks": "check_start_blocks",
    "start_station_fault": "check_station_fault",
    "start_evidence": "check_start_evidence",
}


def upgrade() -> None:
    op.execute((FOLDER / "downtime" / "0036.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.downtime_entry IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE public.downtime_entry NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.downtime_entry) THEN
                RAISE EXCEPTION 'A treatment was entered from paper. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
    """)
    for trigger, function in STARTS.items():
        op.execute(f"""
            DROP TRIGGER {trigger} ON public.care_session;
            CREATE TRIGGER {trigger} AFTER UPDATE ON public.care_session
                FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started')
                EXECUTE FUNCTION public.{function}();
        """)
    op.execute("""
        ALTER TABLE public.session_event DROP CONSTRAINT session_event_command,
            ADD UNIQUE (operator_id, event_id, session_id);
        DROP TABLE public.downtime_review, public.downtime_entry;
        DROP FUNCTION public.from_paper(uuid, uuid, text, uuid),
            public.check_downtime_entry(), public.check_downtime_ended(),
            public.check_downtime_review();
    """)
