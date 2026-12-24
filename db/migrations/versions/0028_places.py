"""Add places on a screen, and version how each one is named and shown."""

from pathlib import Path

from alembic import op

revision = "0028"
down_revision = "0027"

FOLDER = Path(__file__).parents[1]
NEW = ("place_request", "place_decision", "place_setting")
OWNER = """current_user = pg_get_userbyid(
    (SELECT relowner FROM pg_class WHERE oid = 'public.{table}'::regclass))"""
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
# What the fixed functions add in the name of the owner.
MADE = ("region", "site", "billing_entity", "site_entity", *NEW)


def upgrade() -> None:
    op.execute((FOLDER / "places" / "0028.sql").read_text(encoding="utf-8"))
    for table in NEW:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
    for table in MADE:
        owner = OWNER.format(table=table)
        op.execute(
            f"CREATE POLICY owner_select ON public.{table} FOR SELECT USING ({owner})"
        )
        op.execute(
            f"CREATE POLICY owner_insert ON public.{table} FOR INSERT WITH CHECK ({owner})"
        )


def downgrade() -> None:
    for table in NEW:
        op.execute(f"LOCK TABLE public.{table} IN ACCESS EXCLUSIVE MODE")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.place_request)
               OR EXISTS (SELECT FROM public.place_setting) THEN
                RAISE EXCEPTION 'Places were set up here. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.decide_place(uuid, uuid, text, uuid, text);
        DROP FUNCTION public.request_place(uuid, text, text, text, text, text, text, text);
        DROP FUNCTION public.save_place_setting(uuid, integer, text, text, text, text,
            integer);
        DROP FUNCTION public.account_places(text, text);
        DROP TABLE public.place_setting, public.place_decision, public.place_request;
    """)
    for table in MADE:
        if table not in NEW:
            op.execute(f"DROP POLICY owner_select ON public.{table}")
            op.execute(f"DROP POLICY owner_insert ON public.{table}")
