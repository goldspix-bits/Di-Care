"""Move sealed files to another key, and record each move."""

from pathlib import Path

from alembic import op

revision = "0053"
down_revision = "0052"

FOLDER = Path(__file__).parents[1]


def upgrade() -> None:
    op.execute((FOLDER / "patients" / "0053.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.key_change IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.key_change NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.key_change) THEN
                RAISE EXCEPTION 'Key changes are recorded. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.key_change;
        DROP TRIGGER evidence_file_seal ON public.evidence_file;
        DROP TRIGGER evidence_file_immutable ON public.evidence_file;
        DROP FUNCTION public.check_new_seal();
        CREATE TRIGGER evidence_file_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
            ON public.evidence_file
            FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
    """)
