"""Give and end access on a screen, with two people for every grant."""

from pathlib import Path

from alembic import op

revision = "0028"
down_revision = "0026"

FOLDER = Path(__file__).parents[1]
NEW = ("access_request", "access_decision", "access_end")
OWNER = """current_user = pg_get_userbyid(
    (SELECT relowner FROM pg_class WHERE oid = 'public.{table}'::regclass))"""
# What the fixed functions add and change in the name of the owner.
CHANGES = {
    "principal": ("SELECT", "INSERT"),
    "assignment": ("INSERT", "UPDATE"),
    "policy_binding": ("INSERT", "UPDATE"),
    **dict.fromkeys(NEW, ("SELECT", "INSERT")),
}


def upgrade() -> None:
    op.execute((FOLDER / "access" / "0028.sql").read_text(encoding="utf-8"))
    for table in NEW:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    for table, verbs in CHANGES.items():
        for verb in verbs:
            rule = "WITH CHECK" if verb == "INSERT" else "USING"
            op.execute(
                f"CREATE POLICY owner_{verb.lower()} ON public.{table} FOR {verb} "
                f"{rule} ({OWNER.format(table=table)})"
            )


def downgrade() -> None:
    for table in NEW:
        op.execute(f"LOCK TABLE public.{table} IN ACCESS EXCLUSIVE MODE")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.access_request)
               OR EXISTS (SELECT FROM public.access_end) THEN
                RAISE EXCEPTION 'Access was given or ended here. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.list_access();
        DROP FUNCTION public.end_access(uuid, uuid, text);
        DROP FUNCTION public.decide_access(uuid, uuid, text, uuid, text);
        DROP FUNCTION public.request_access(uuid, text, text, text, text, timestamptz,
            timestamptz, text);
        DROP FUNCTION public.require_admin(), public.lock_people();
        DROP FUNCTION public.account_assignments(text, text);
        DROP TABLE public.access_end, public.access_decision, public.access_request;
    """)
    for table, verbs in CHANGES.items():
        if table not in NEW:
            for verb in verbs:
                op.execute(f"DROP POLICY owner_{verb.lower()} ON public.{table}")
