"""Keep the photo of a bill, and what somebody read on it."""

from pathlib import Path

from alembic import op

revision = "0039"
down_revision = "0038"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    op.execute((FOLDER / "receipts" / "0039.sql").read_text(encoding="utf-8"))
    for table in ("evidence_file", "expense_detail"):
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.evidence_file, public.expense_detail
            IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.evidence_file NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.expense_detail NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.evidence_file)
                OR EXISTS (SELECT FROM public.expense_detail) THEN
                RAISE EXCEPTION 'Receipts exist. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.expense_detail, public.evidence_file;
    """)
