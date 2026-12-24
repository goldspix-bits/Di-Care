"""Print a label again with its history, and send goods back to a supplier."""

from pathlib import Path

from alembic import op

revision = "0033"
down_revision = "0032"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("label_reprint", "supplier_return")


def upgrade() -> None:
    op.execute((FOLDER / "warehouse" / "0033.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"LOCK TABLE public.{table} IN ACCESS EXCLUSIVE MODE")
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.label_reprint)
               OR EXISTS (SELECT FROM public.supplier_return) THEN
                RAISE EXCEPTION 'A label was printed again or goods were returned. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TRIGGER returned_unit ON public.serial_unit;
        DROP TRIGGER movement_return ON public.stock_movement;
        DROP TRIGGER movement_source ON public.stock_movement;
        CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
            FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in',
                'adjustment', 'discard'))
            EXECUTE FUNCTION public.check_stock_movement();
        DROP TABLE public.supplier_return, public.label_reprint;
        DROP FUNCTION public.check_label_reprint(), public.check_supplier_return(),
            public.check_return_movement(), public.apply_supplier_return(),
            public.check_returned_unit(), public.require_warehouse();
        ALTER TABLE public.serial_unit DROP CONSTRAINT serial_state,
            ADD CONSTRAINT serial_state CHECK (state IN
                ('AVAILABLE', 'EXHAUSTED', 'DISCARDED', 'HELD', 'UNTESTED'));
    """)
    # The rules for movements as the migration for reuse wrote them.
    reuse = (FOLDER / "reuse" / "0030.sql").read_text(encoding="utf-8")
    start = reuse.index(
        "ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind"
    )
    op.execute(reuse[start : reuse.index(";", start) + 1])
