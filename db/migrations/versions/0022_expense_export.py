"""Add expenses with an independent decision, and their export."""

from pathlib import Path

from alembic import op

revision = "0022"
down_revision = "0021"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("expense", "expense_decision", "export_line", "export_ack")


def upgrade() -> None:
    op.execute((FOLDER / "expenses" / "0022.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)
    op.execute(
        "CREATE POLICY decided ON public.expense FOR UPDATE "
        f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
    )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.expense IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.expense NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.expense) THEN
                RAISE EXCEPTION 'Expenses exist. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.decide_expense(uuid, uuid, text, uuid, text);
        DROP TABLE public.export_ack, public.export_line, public.expense_decision,
            public.expense;
        DROP FUNCTION public.check_expense(), public.check_expense_change(),
            public.expense_answer(uuid, uuid, text, uuid),
            public.lock_expense_source(uuid, uuid, text, text);
    """)
