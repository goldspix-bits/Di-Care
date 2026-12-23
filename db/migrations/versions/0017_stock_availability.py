"""Add reservations, holds, transfers and the usable quantity of each lot."""

from pathlib import Path

from alembic import op

revision = "0017"
down_revision = "0016"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
# The other end of a transfer can read both legs.
OTHER_END = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND other_site_id::text = current_setting('care.site_id', true)
    AND coalesce(other_entity_id::text, 'site')
        = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
CLOSING = {"stock_reservation": "cancel_event_id", "stock_hold": "lift_event_id"}


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "availability" / "0017.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in (*CLOSING, "transfer_leg"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE})"
        )
        opened = f" AND {CLOSING[table]} IS NULL" if table in CLOSING else ""
        op.execute(
            f"CREATE POLICY capture ON public.{table} FOR INSERT "
            f"WITH CHECK ({SCOPE} AND {ACTOR}{opened})"
        )
    for table in CLOSING:
        op.execute(
            f"CREATE POLICY close_once ON public.{table} FOR UPDATE "
            f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
        )
    op.execute(
        "CREATE POLICY other_end_read ON public.transfer_leg FOR SELECT "
        f"USING ({OTHER_END})"
    )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.stock_reservation, public.stock_hold, public.transfer_leg,
            public.stock_movement IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.stock_reservation NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.stock_hold NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.transfer_leg NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.stock_reservation)
                OR EXISTS (SELECT FROM public.stock_hold)
                OR EXISTS (SELECT FROM public.transfer_leg) THEN
                RAISE EXCEPTION 'Stock was reserved, held or moved. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP INDEX public.movement_transfer_once;
        DROP TRIGGER movement_transfer ON public.stock_movement;
        DROP TRIGGER movement_source ON public.stock_movement;
        CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
            FOR EACH ROW EXECUTE FUNCTION public.check_stock_movement();
        ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
            DROP CONSTRAINT movement_shape, DROP CONSTRAINT movement_serial;
        ALTER TABLE public.stock_movement
            ADD CHECK (kind IN ('receipt', 'issue', 'use', 'waste')),
            ADD CHECK (CASE WHEN kind = 'receipt'
                THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
                ELSE qty_signed < 0 AND event_id IS NOT NULL
                    AND session_id IS NOT NULL END),
            ADD CHECK (CASE kind WHEN 'issue' THEN serial_id IS NOT NULL
                WHEN 'waste' THEN true ELSE serial_id IS NULL END);
        DROP VIEW public.lot_availability CASCADE;
        DROP TABLE public.stock_reservation, public.stock_hold, public.transfer_leg;
        DROP FUNCTION public.check_transfer_movement(), public.post_transfer_movement(),
            public.check_transfer_leg(), public.check_stock_close(),
            public.lock_held_lot(), public.check_reservation(),
            public.require_usable(uuid, uuid, text, uuid, numeric);
    """)
