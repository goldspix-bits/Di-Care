"""Add stable booking identity, sessions, their events and service dispositions."""

from pathlib import Path

from alembic import op

revision = "0009"
down_revision = "0008"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "sessions" / "0009.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    op.execute(
        f"CREATE POLICY capture ON public.external_booking FOR INSERT WITH CHECK ({SCOPE})"
    )
    for table in ("care_session", "session_event", "service_disposition"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
        op.execute(
            f"CREATE POLICY capture ON public.{table} FOR INSERT "
            f"WITH CHECK ({SCOPE} AND {ACTOR})"
        )
    op.execute(
        f"CREATE POLICY advance ON public.care_session FOR UPDATE "
        f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
    )


def downgrade() -> None:
    # Dropping these tables would erase accepted care records. An owner without
    # superuser rights sees no rows here until row security stops being forced.
    op.execute("ALTER TABLE public.care_session NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.care_session) THEN
                RAISE EXCEPTION 'Sessions exist. Repair forward or restore a snapshot'
                    USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    for table in ("service_disposition", "session_event", "care_session"):
        op.drop_table(table, schema="public")
    for function in (
        "check_service_disposition",
        "check_session_event",
        "check_session_change",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
    op.execute("DROP POLICY capture ON public.external_booking")
    op.execute("DROP INDEX public.import_row_service_date")
    op.execute("""
        ALTER TABLE public.external_booking
            DROP CONSTRAINT booking_identity,
            DROP COLUMN booking_id,
            DROP COLUMN entity_key
    """)
