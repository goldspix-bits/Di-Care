"""Track tablets, scanners and printers, their faults and their replacement."""

from pathlib import Path

from alembic import op

revision = "0037"
down_revision = "0036"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""


def upgrade() -> None:
    op.execute((FOLDER / "hardware" / "0037.sql").read_text(encoding="utf-8"))
    op.execute(f"""
        -- Without a policy, nobody but the owner of the functions reaches a row.
        ALTER TABLE public.hardware ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.hardware_case ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.device_contact ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.device_contact FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_read ON public.device_contact FOR SELECT USING ({SCOPE});
        CREATE POLICY seen ON public.device_contact FOR INSERT WITH CHECK ({SCOPE});
        CREATE POLICY seen_again ON public.device_contact FOR UPDATE
            USING ({SCOPE}) WITH CHECK ({SCOPE});
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.hardware IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.hardware) THEN
                RAISE EXCEPTION 'Hardware is registered. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.list_hardware_cases(), public.list_hardware(),
            public.change_hardware(uuid, text, uuid, jsonb), public.holds_role(text[]);
        DROP TABLE public.device_contact, public.hardware_case, public.hardware;
    """)
