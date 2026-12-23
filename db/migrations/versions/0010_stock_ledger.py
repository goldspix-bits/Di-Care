"""Add accepted serial uses, actual components and the stock movement ledger."""

from pathlib import Path

from alembic import op

revision = "0010"
down_revision = "0009"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
# Read by the backfill. An owner without superuser rights would otherwise see
# no rows and leave the ledger incomplete.
SOURCES = ("session_event", "observation", "lot_receipt")


def upgrade() -> None:
    for table in SOURCES:
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    schema = Path(__file__).parents[1] / "ledger" / "0010.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in SOURCES:
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    for table in ("serial_use", "actual_component", "stock_movement"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
        op.execute(
            f"CREATE POLICY capture ON public.{table} FOR INSERT "
            f"WITH CHECK ({SCOPE} AND {ACTOR})"
        )
    # Labels are created by the warehouse and later consumed by another person.
    # The serial_change trigger limits what this may alter.
    op.execute(
        f"CREATE POLICY allocate ON public.serial_unit FOR UPDATE "
        f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
    )


def downgrade() -> None:
    # Receipts can be posted again. Accepted uses and discards cannot.
    for table in ("serial_use", "serial_unit"):
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.serial_use)
               OR EXISTS (SELECT FROM public.serial_unit WHERE version <> 0) THEN
                RAISE EXCEPTION 'Uses exist. Repair forward or restore a snapshot'
                    USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    op.execute("ALTER TABLE public.serial_unit FORCE ROW LEVEL SECURITY")
    op.execute("DROP TRIGGER receipt_movement ON public.lot_receipt")
    op.execute("DROP TRIGGER label_stock ON public.serial_unit")
    for table in ("stock_movement", "actual_component", "serial_use"):
        op.drop_table(table, schema="public")
    op.execute("DROP POLICY allocate ON public.serial_unit")
    op.execute("DROP TRIGGER serial_change ON public.serial_unit")
    op.execute("ALTER TABLE public.serial_unit DROP CONSTRAINT serial_state")
    op.execute("""
        CREATE TRIGGER immutable_catalogue BEFORE UPDATE OR DELETE ON public.serial_unit
            FOR EACH ROW EXECUTE FUNCTION public.reject_catalogue_change()
    """)
    for function in (
        "post_receipt_movement",
        "check_stock_movement",
        "check_label_stock",
        "check_serial_use",
        "check_serial_change",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
    op.execute("DROP FUNCTION public.lock_stock_lot(uuid, uuid, text, uuid)")
