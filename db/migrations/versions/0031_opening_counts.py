"""Turn the count of the first day into stock, once the centre lead signed it."""

from pathlib import Path

from alembic import op

revision = "0031"
down_revision = "0030"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("opening_count", "opening_signature")


def upgrade() -> None:
    op.execute((FOLDER / "opening" / "0031.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.opening_count IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.opening_count NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.opening_count) THEN
                RAISE EXCEPTION 'An opening count was recorded. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TRIGGER opening_receipt ON public.goods_receipt;
        DROP FUNCTION public.check_opening_receipt();
        DROP TABLE public.opening_signature, public.opening_count;
        DROP FUNCTION public.check_opening_signature(), public.keep_opening();
    """)
