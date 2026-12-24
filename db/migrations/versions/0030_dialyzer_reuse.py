"""Use a dialyzer once, unless reuse is approved and its cleaning passed the test."""

from pathlib import Path

from alembic import op

revision = "0030"
down_revision = "0029"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("reuse_policy", "reuse_decision", "reuse_release", "serial_discard")


def upgrade() -> None:
    op.execute((FOLDER / "reuse" / "0030.sql").read_text(encoding="utf-8"))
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
            IF EXISTS (SELECT FROM public.reuse_policy)
               OR EXISTS (SELECT FROM public.serial_discard) THEN
                RAISE EXCEPTION 'Reuse or a discard was recorded. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text);
        DROP TRIGGER serial_use_released ON public.serial_use;
        DROP FUNCTION public.check_reuse();
        DROP TRIGGER movement_discard ON public.stock_movement;
        DROP FUNCTION public.check_discard_movement();
        DROP TRIGGER movement_source ON public.stock_movement;
        CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
            FOR EACH ROW
            WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in', 'adjustment'))
            EXECUTE FUNCTION public.check_stock_movement();
        ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
            DROP CONSTRAINT movement_shape, DROP CONSTRAINT movement_serial,
            ADD CONSTRAINT movement_serial CHECK (CASE kind
                WHEN 'issue' THEN serial_id IS NOT NULL
                WHEN 'waste' THEN true ELSE serial_id IS NULL END);
        DROP TRIGGER use_limit ON public.serial_unit;
        DROP FUNCTION public.set_use_limit();
        DROP FUNCTION public.reuse_block(uuid, timestamptz);
        DROP FUNCTION public.reuse_policy_at(uuid, timestamptz);
        DROP TABLE public.serial_discard, public.reuse_release, public.reuse_decision,
            public.reuse_policy;
        DROP FUNCTION public.check_reuse_release(), public.apply_discard(),
            public.apply_release();
    """)
    op.execute("""
        ALTER TABLE public.serial_unit NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.serial_unit DISABLE TRIGGER USER;
        UPDATE public.serial_unit SET state = 'AVAILABLE' WHERE state = 'UNTESTED';
        ALTER TABLE public.serial_unit ENABLE TRIGGER USER;
        ALTER TABLE public.serial_unit FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.serial_unit DROP CONSTRAINT serial_state,
            ADD CONSTRAINT serial_state
                CHECK (state IN ('AVAILABLE', 'EXHAUSTED', 'DISCARDED', 'HELD'));
    """)
    # The rules as the earlier migrations wrote them.
    conflicts = (FOLDER / "conflicts" / "0018.sql").read_text(encoding="utf-8")
    start = conflicts.index("CREATE OR REPLACE FUNCTION public.check_serial_change()")
    op.execute(conflicts[start : conflicts.index("$$;", start) + 3])
    start = conflicts.index("CREATE FUNCTION public.open_dispute()")
    op.execute(
        conflicts[start : conflicts.index("$$;", start) + 3].replace(
            "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"
        )
    )
    decisions = (FOLDER / "decisions" / "0021.sql").read_text(encoding="utf-8")
    start = decisions.index("ADD CONSTRAINT movement_kind")
    op.execute(
        "ALTER TABLE public.stock_movement "
        + decisions[start : decisions.index(";", start) + 1]
    )
