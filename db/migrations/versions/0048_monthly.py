"""Keep the totals that a centre types once a month."""

from pathlib import Path

from alembic import op

revision = "0048"
down_revision = "0047"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""


def upgrade() -> None:
    op.execute((FOLDER / "monthly" / "0048.sql").read_text(encoding="utf-8"))
    op.execute(f"""
        ALTER TABLE public.month_total ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.month_total FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_read ON public.month_total FOR SELECT USING ({SCOPE});
        CREATE POLICY typed ON public.month_total FOR INSERT WITH CHECK ({SCOPE}
            AND actor_id::text = current_setting('care.principal_id', true));
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.month_total IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE public.month_total NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.month_total) THEN
                RAISE EXCEPTION 'Totals of a month exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.month_total;
    """)
