"""Add scoped receipts, immutable audit and a transactional outbox."""

from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "events" / "0006.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    scope = """(SELECT public.scope_active())
        AND operator_id::text = current_setting('care.operator_id', true)
        AND site_id::text = current_setting('care.site_id', true)
        AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
    principal = (
        f"({scope}) AND actor_id::text = current_setting('care.principal_id', true)"
    )
    for table in ("command_receipt", "event_audit", "event_outbox"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY capture ON public.{table} FOR INSERT WITH CHECK ({principal})"
        )
    op.execute(
        f"CREATE POLICY own_receipts ON public.command_receipt FOR SELECT USING ({principal})"
    )
    op.execute(
        f"CREATE POLICY worker_read ON public.event_outbox FOR SELECT USING ({scope})"
    )
    op.execute(
        f"CREATE POLICY worker_retry ON public.event_outbox FOR UPDATE "
        f"USING ({scope}) WITH CHECK ({scope})"
    )


def downgrade() -> None:
    op.drop_table("event_outbox", schema="public")
    op.drop_table("event_audit", schema="public")
    op.drop_table("command_receipt", schema="public")
    op.execute("DROP TRIGGER observation_immutable ON public.observation")
    op.execute("DROP FUNCTION public.reject_event_mutation()")
    op.execute("""
        ALTER TABLE public.observation
            DROP CONSTRAINT observation_device_once,
            DROP CONSTRAINT observation_device_sequence,
            DROP COLUMN device_sequence,
            DROP COLUMN device_id
    """)
