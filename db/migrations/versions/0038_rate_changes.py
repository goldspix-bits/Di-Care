"""Let finance change rates, with a second person who approves."""

from pathlib import Path

from alembic import op

revision = "0038"
down_revision = "0037"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND entity_id::text = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
OWNER = """current_user = pg_get_userbyid(
    (SELECT relowner FROM pg_class WHERE oid = 'public.service_rate'::regclass))"""


def upgrade() -> None:
    op.execute((FOLDER / "rates" / "0038.sql").read_text(encoding="utf-8"))
    for table in ("rate_change", "rate_decision"):
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)
    op.execute(f"""
        CREATE POLICY decided ON public.rate_change FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE});
        CREATE POLICY ended ON public.service_rate FOR UPDATE
            USING ({SCOPE} AND {OWNER}) WITH CHECK ({SCOPE} AND {OWNER});
    """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.rate_change IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.rate_change NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.rate_change) THEN
                RAISE EXCEPTION 'Rate changes exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.decide_rate(uuid, uuid, text, uuid, text);
        DROP POLICY ended ON public.service_rate;
        DROP TRIGGER service_rate_end ON public.service_rate;
        DROP FUNCTION public.check_rate_end();
        DROP TRIGGER service_rate_immutable ON public.service_rate;
        CREATE TRIGGER service_rate_immutable
            BEFORE UPDATE OR DELETE OR TRUNCATE ON public.service_rate
            FOR EACH STATEMENT EXECUTE FUNCTION public.reject_service_rate_change();
        DROP TABLE public.rate_decision, public.rate_change CASCADE;
        DROP FUNCTION public.check_new_rate_change();
    """)
