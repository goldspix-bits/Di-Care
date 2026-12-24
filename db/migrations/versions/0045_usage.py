"""Reports about this installation, which its administrator can switch off."""

from pathlib import Path

from alembic import op

revision = "0045"
down_revision = "0044"

FOLDER = Path(__file__).parents[1]
NEW = {
    "installation": ("SELECT", "UPDATE"),
    "usage_choice": ("SELECT", "INSERT"),
    "usage_report": ("SELECT", "INSERT", "UPDATE"),
}
# Read only by the one function that answers yes or no.
COUNTED = ("session_event", "observation", "serial_use")
OWNER = """current_user = pg_get_userbyid(
    (SELECT relowner FROM pg_class WHERE oid = 'public.{table}'::regclass))"""


def upgrade() -> None:
    op.execute((FOLDER / "usage" / "0045.sql").read_text(encoding="utf-8"))
    for table, verbs in NEW.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        for verb in verbs:
            rule = "WITH CHECK" if verb == "INSERT" else "USING"
            op.execute(
                f"CREATE POLICY owner_{verb.lower()} ON public.{table} FOR {verb} "
                f"{rule} ({OWNER.format(table=table)})"
            )
    for table in COUNTED:
        op.execute(f"""
            CREATE POLICY usage_count ON public.{table} FOR SELECT USING (
                (SELECT current_setting('care.usage_count', true)) = 'on'
                AND {OWNER.format(table=table)})""")


def downgrade() -> None:
    for table in NEW:
        op.execute(f"LOCK TABLE public.{table} IN ACCESS EXCLUSIVE MODE")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.usage_choice) THEN
                RAISE EXCEPTION 'A choice about reports exists. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.usage_renew();
        DROP FUNCTION public.usage_sent(bigint);
        DROP FUNCTION public.usage_next();
        DROP FUNCTION public.usage_prepare(text, text);
        DROP FUNCTION public.usage_scanned(date);
        DROP FUNCTION public.usage_configured(boolean);
        DROP FUNCTION public.choose_usage_reporting(boolean, bigint);
        DROP FUNCTION public.usage_choose(boolean, text, uuid, uuid);
        DROP FUNCTION public.read_usage_reporting();
        DROP FUNCTION public.usage_latest();
    """)
    for table in COUNTED:
        op.execute(f"DROP POLICY usage_count ON public.{table}")
    for table in reversed(NEW):
        op.execute(f"DROP TABLE public.{table}")
