"""Keep the files of a public scheme, read-only and apart from the sessions."""

from pathlib import Path

from alembic import op

revision = "0040"
down_revision = "0039"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND entity_id::text = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
# Rows only go into an import of the same person. Single comparisons, because a
# compared row reads back in another form, and a restore would report a difference.
OWN = """EXISTS (SELECT FROM public.scheme_import i
    WHERE i.operator_id = scheme_row.operator_id AND i.site_id = scheme_row.site_id
      AND i.entity_id = scheme_row.entity_id AND i.id = scheme_row.import_id
      AND i.outcome = 'imported'
      AND i.actor_id::text = current_setting('care.principal_id', true))"""


def upgrade() -> None:
    op.execute((FOLDER / "scheme" / "0040.sql").read_text(encoding="utf-8"))
    for table, own in (("scheme_import", ACTOR), ("scheme_row", OWN)):
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {own});
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.scheme_import IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.scheme_import NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.scheme_import) THEN
                RAISE EXCEPTION 'Scheme files exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.scheme_row, public.scheme_import;
    """)
