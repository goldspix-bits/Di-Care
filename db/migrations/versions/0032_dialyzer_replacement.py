"""Let one session use a second dialyzer that replaces the first."""

from pathlib import Path

from alembic import op

revision = "0032"
down_revision = "0031"


def upgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "replacement" / "0032.sql").read_text(
            encoding="utf-8"
        )
    )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.serial_use IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.serial_use NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.serial_use WHERE replaces IS NOT NULL) THEN
                RAISE EXCEPTION 'A dialyzer was replaced during a session. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        ALTER TABLE public.serial_use FORCE ROW LEVEL SECURITY;
        DROP TRIGGER serial_use_replacement ON public.serial_use;
        DROP FUNCTION public.check_replacement();
        DROP INDEX public.serial_use_first, public.serial_use_replaced_once,
            public.serial_claim_session;
        CREATE UNIQUE INDEX serial_claim_session ON public.serial_claim
            (operator_id, site_id, entity_key, session_id) WHERE decision = 'accepted';
        ALTER TABLE public.serial_use DROP COLUMN replaces, DROP COLUMN replaced_reason,
            ADD UNIQUE (operator_id, site_id, entity_key, session_id);
    """)
