"""Add weekly digests, their sources and their delivery."""

from pathlib import Path

from alembic import op

revision = "0024"
down_revision = "0023"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ME = "::text = current_setting('care.principal_id', true)"
# What a person may see, and what a person may add, beyond the scope itself.
RULES = {
    "digest_revision": ("true", f"actor_id{ME}"),
    "digest_source": ("true", "true"),
    "digest_delivery": (
        f"recipient_id{ME}",
        f"actor_id{ME} AND recipient_id IN (SELECT public.digest_recipients())",
    ),
}


def upgrade() -> None:
    op.execute((FOLDER / "digest" / "0024.sql").read_text(encoding="utf-8"))
    for table, (seen, added) in RULES.items():
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT
                USING ({SCOPE} AND {seen});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {added});
        """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.digest_revision IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.digest_revision NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.digest_revision) THEN
                RAISE EXCEPTION 'Digests exist. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.digest_delivery, public.digest_source, public.digest_revision;
        DROP FUNCTION public.check_digest(), public.digest_recipients();
    """)
