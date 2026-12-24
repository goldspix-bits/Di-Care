"""Keep what a reading service proposed, who confirmed it, and what the bot let in."""

from pathlib import Path

from alembic import op

revision = "0041"
down_revision = "0040"

FOLDER = Path(__file__).parents[1]
TABLES = ("extraction", "extraction_review", "bot_phone", "bot_message")
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ME = "current_setting('care.principal_id', true)"


def upgrade() -> None:
    op.execute((FOLDER / "assist" / "0041.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND actor_id::text = {ME});
        """)
    op.execute(f"""
        CREATE POLICY ended ON public.bot_phone FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE} AND ended_by::text = {ME});
    """)


def downgrade() -> None:
    locks = ", ".join(f"public.{table}" for table in TABLES)
    open_all = "\n".join(
        f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY;" for table in TABLES
    )
    op.execute(f"""
        LOCK TABLE {locks} IN ACCESS EXCLUSIVE MODE;
        {open_all}
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.extraction)
                OR EXISTS (SELECT FROM public.bot_phone)
                OR EXISTS (SELECT FROM public.bot_message) THEN
                RAISE EXCEPTION 'Photo readings exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.bot_message, public.bot_phone, public.extraction_review,
            public.extraction;
        DROP FUNCTION public.check_bot_message(), public.check_bot_phone();
    """)
