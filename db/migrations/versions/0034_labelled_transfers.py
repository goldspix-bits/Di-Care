"""Send labelled units between places, and settle what never arrived."""

from pathlib import Path

from alembic import op

revision = "0034"
down_revision = "0033"

FOLDER = Path(__file__).parents[1]


def _function(folder: str, file: str, name: str) -> str:
    """A function exactly as an earlier migration wrote it."""
    source = (FOLDER / folder / file).read_text(encoding="utf-8")
    start = source.index(f"CREATE FUNCTION public.{name}()")
    return source[start : source.index("$$;", start) + 3].replace(
        "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1
    )


def upgrade() -> None:
    op.execute((FOLDER / "shipments" / "0034.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.transfer_leg, public.serial_unit IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.transfer_leg NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.transfer_leg
                       WHERE serials <> '{}' OR kind IN ('back', 'lost')) THEN
                RAISE EXCEPTION 'Labelled units were sent or a transfer was settled. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        ALTER TABLE public.transfer_leg FORCE ROW LEVEL SECURITY;
        DROP FUNCTION public.transfer_places();
        DROP TRIGGER sent_unit ON public.serial_unit;
        DROP TRIGGER transferred_label ON public.serial_unit;
        DROP TRIGGER warehouse_label ON public.serial_unit;
        CREATE TRIGGER warehouse_label BEFORE INSERT ON public.serial_unit
            FOR EACH ROW EXECUTE FUNCTION public.check_warehouse_label();
        DROP FUNCTION public.check_sent_unit(), public.check_transferred_label();
        DROP INDEX public.serial_unit_live, public.serial_unit_serial;
        ALTER TABLE public.serial_unit
            DROP CONSTRAINT serial_state, DROP CONSTRAINT serial_origin,
            DROP CONSTRAINT serial_unit_lot, DROP CONSTRAINT serial_unit_transfer,
            DROP COLUMN transfer_event_id,
            ADD CONSTRAINT serial_state CHECK (state IN ('AVAILABLE', 'EXHAUSTED',
                'DISCARDED', 'HELD', 'UNTESTED', 'RETURNED')),
            ADD CONSTRAINT serial_unit_check CHECK (
                (owner = 'OPERATOR' AND lot_id IS NOT NULL AND lot_receipt_id IS NOT NULL
                    AND issued_location = 'WAREHOUSE')
                OR (owner = 'BYO' AND lot_id IS NULL AND lot_receipt_id IS NULL
                    AND patient_ref IS NOT NULL AND provenance_ref IS NOT NULL
                    AND btrim(provenance_ref) <> '')),
            ADD UNIQUE (operator_id, normalized_serial);
        DROP INDEX public.transfer_leg_once, public.transfer_leg_settled;
        ALTER TABLE public.transfer_leg
            DROP COLUMN serials, DROP COLUMN reason,
            DROP CONSTRAINT transfer_leg_kind, DROP CONSTRAINT transfer_leg_id,
            DROP CONSTRAINT transfer_leg_pkey,
            ADD PRIMARY KEY (operator_id, transfer_id, lot_id, kind),
            ADD UNIQUE (operator_id, transfer_id, kind),
            ADD UNIQUE (operator_id, event_id),
            ADD CONSTRAINT transfer_leg_kind_check CHECK (kind IN ('out', 'in')),
            ADD CONSTRAINT transfer_leg_check1
                CHECK (kind = 'in' OR transfer_id = event_id);
        DROP INDEX public.movement_transfer_once;
        CREATE UNIQUE INDEX movement_transfer_once ON public.stock_movement
            (operator_id, event_id) WHERE kind IN ('transfer_out', 'transfer_in');
        ALTER TABLE public.stock_movement DROP CONSTRAINT movement_serial,
            ADD CONSTRAINT movement_serial CHECK (CASE
                WHEN kind IN ('issue', 'discard') THEN serial_id IS NOT NULL
                WHEN kind IN ('waste', 'return') THEN true ELSE serial_id IS NULL END);
    """)
    for name in (
        "check_transfer_leg",
        "post_transfer_movement",
        "check_transfer_movement",
    ):
        op.execute(_function("availability", "0017.sql", name))
