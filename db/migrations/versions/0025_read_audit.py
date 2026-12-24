"""Record each read of scoped data, allowed or denied."""

from pathlib import Path

from alembic import op

revision = "0025"
down_revision = "0024"

FOLDER = Path(__file__).parents[1]


def upgrade() -> None:
    op.execute((FOLDER / "reads" / "0025.sql").read_text(encoding="utf-8"))
    # The application adds rows in its own name. It has no way to read them.
    op.execute("""
        ALTER TABLE public.read_audit ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.read_audit FORCE ROW LEVEL SECURITY;
        CREATE POLICY capture ON public.read_audit FOR INSERT
            WITH CHECK ((SELECT public.scope_active())
                AND operator_id::text = current_setting('care.operator_id', true)
                AND site_id::text = current_setting('care.site_id', true)
                AND coalesce(entity_id::text, 'site')
                    = current_setting('care.entity_id', true)
                AND actor_id::text = current_setting('care.principal_id', true));
    """)


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.read_audit IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.read_audit NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.read_audit) THEN
                RAISE EXCEPTION 'Read audit exists. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.read_audit;
    """)
