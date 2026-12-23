"""Keep competing claims about a labelled unit and open one review for them."""

from pathlib import Path

from alembic import op

revision = "0018"
down_revision = "0017"

SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ACTOR = "actor_id::text = current_setting('care.principal_id', true)"
TABLES = ("serial_claim", "dispute", "dispute_member")


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "conflicts" / "0018.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    for table in TABLES:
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
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT "
            "EXECUTE FUNCTION public.reject_event_mutation()"
        )


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.serial_unit, public.serial_use, public.serial_claim,
            public.dispute, public.dispute_member IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.serial_claim NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            -- An accepted claim only repeats its use. A contested one is evidence.
            IF EXISTS (SELECT FROM public.serial_claim WHERE decision = 'contested') THEN
                RAISE EXCEPTION 'Competing claims exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TRIGGER use_claim ON public.serial_use;
        DROP TABLE public.dispute_member, public.dispute, public.serial_claim;
        DROP FUNCTION public.open_dispute(), public.accept_claim(),
            public.check_serial_claim();
        CREATE OR REPLACE FUNCTION public.check_serial_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR NEW.version <> OLD.version + 1
               OR OLD.state <> 'AVAILABLE'
               OR (to_jsonb(OLD)
                     - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
                  IS DISTINCT FROM
                  (to_jsonb(NEW)
                     - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
            THEN
                RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END
        $$;
    """)
