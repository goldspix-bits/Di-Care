"""Names for stations, loops, meters and people, in place of their numbers."""

from pathlib import Path

from alembic import op

revision = "0044"
down_revision = "0043"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""


def upgrade() -> None:
    op.execute((FOLDER / "names" / "0044.sql").read_text(encoding="utf-8"))
    op.execute(f"""
        ALTER TABLE public.asset_name ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.asset_name FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_read ON public.asset_name FOR SELECT USING ({SCOPE});
    """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.asset_name, public.principal IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.asset_name NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.asset_name) OR EXISTS (
                SELECT FROM public.principal WHERE display_name IS NOT NULL) THEN
                RAISE EXCEPTION 'Names exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.colleagues();
        ALTER TABLE public.principal DROP COLUMN display_name;
        DROP TABLE public.asset_name;
    """)
