"""Add independent decisions on counted differences, and their reversal."""

from pathlib import Path

from alembic import op

revision = "0021"
down_revision = "0020"

FOLDER = Path(__file__).parents[1]
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("adjustment", "adjustment_decision", "movement_link")
# The last join of the view: a case of the last count makes a lot unknown.
LAST_CASE = "= (last.operator_id, last.site_id, last.entity_key, last.id)"
# A corrected case no longer does, unless a movement from before its count arrived
# later. Then the same difference may have been taken off twice.
UNSETTLED = """
                 AND (v.state = 'open' OR EXISTS (
                     SELECT FROM public.count_line b
                     JOIN public.count_snapshot s
                       ON (s.operator_id, s.site_id, s.entity_key, s.id)
                          = (b.operator_id, b.site_id, b.entity_key, b.snapshot_id)
                     JOIN public.stock_movement x
                       ON (x.operator_id, x.site_id, x.entity_key, x.lot_id)
                          = (b.operator_id, b.site_id, b.entity_key, b.lot_id)
                     LEFT JOIN public.observation o
                       ON (o.operator_id, o.event_id) = (x.operator_id, x.event_id)
                     WHERE (b.operator_id, b.site_id, b.entity_key, b.id)
                           = (v.operator_id, v.site_id, v.entity_key, v.line_id)
                       AND x.kind <> 'adjustment'
                       AND coalesce(o.occurred_at, x.created_at) <= s.cutoff
                       AND NOT EXISTS (
                           SELECT FROM public.snapshot_movement k
                           WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id,
                                  k.movement_id)
                                 = (s.operator_id, s.site_id, s.entity_key, s.id, x.id))
                 ))"""


def _availability(only_open: bool) -> str:
    """The view of 0017, in which a settled case no longer counts."""
    text = (FOLDER / "availability" / "0017.sql").read_text(encoding="utf-8")
    start = text.index("CREATE VIEW public.lot_availability")
    view = text[start : text.index(";\n", start) + 1]
    if view.count(LAST_CASE) != 1:
        raise RuntimeError("The view of 0017 is not the expected one")
    if only_open:
        view = view.replace(LAST_CASE, LAST_CASE + UNSETTLED)
    return view.replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1)


def upgrade() -> None:
    op.execute((FOLDER / "decisions" / "0021.sql").read_text(encoding="utf-8"))
    op.execute(_availability(only_open=True))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND {ACTOR});
        """)
    for table in ("adjustment", "variance_case"):
        op.execute(
            f"CREATE POLICY decided ON public.{table} FOR UPDATE "
            f"USING ({SCOPE}) WITH CHECK ({SCOPE})"
        )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.adjustment, public.stock_movement, public.variance_case
            IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.adjustment NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.adjustment) THEN
                RAISE EXCEPTION 'Stock decisions exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP FUNCTION public.decide_adjustment(uuid, uuid, text, uuid, text),
            public.same_hand(uuid, timestamptz);
        DROP TRIGGER movement_adjustment ON public.stock_movement;
        DROP TRIGGER movement_source ON public.stock_movement;
        CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
            FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in'))
            EXECUTE FUNCTION public.check_stock_movement();
        DROP INDEX public.movement_adjustment_once;
        ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
            DROP CONSTRAINT movement_shape,
            ADD CONSTRAINT movement_kind CHECK (kind IN ('receipt', 'issue', 'use',
                'waste', 'transfer_out', 'transfer_in')),
            ADD CONSTRAINT movement_shape CHECK (CASE
                WHEN kind = 'receipt'
                    THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
                WHEN kind = 'transfer_in'
                    THEN qty_signed > 0 AND event_id IS NOT NULL AND session_id IS NULL
                WHEN kind = 'transfer_out'
                    THEN qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NULL
                ELSE qty_signed < 0 AND event_id IS NOT NULL
                    AND session_id IS NOT NULL END);
        DROP POLICY decided ON public.variance_case;
        DROP TRIGGER case_change ON public.variance_case;
        DROP TRIGGER variance_case_kept ON public.variance_case;
        CREATE TRIGGER variance_case_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
            ON public.variance_case FOR EACH STATEMENT
            EXECUTE FUNCTION public.reject_event_mutation();
    """)
    op.execute(_availability(only_open=False))
    op.execute("""
        ALTER TABLE public.variance_case DROP CONSTRAINT case_state,
            ADD CONSTRAINT variance_case_state_check CHECK (state = 'open');
        DROP TABLE public.movement_link, public.adjustment_decision, public.adjustment;
        DROP FUNCTION public.check_adjustment(), public.check_adjustment_change(),
            public.check_case_change(), public.check_adjustment_movement(),
            public.require_current_case(uuid, uuid, text, uuid, boolean);
    """)
