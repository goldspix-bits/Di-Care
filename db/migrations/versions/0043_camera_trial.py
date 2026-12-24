"""Keep what fixed cameras on meters showed, apart from the readings."""

from pathlib import Path

from alembic import op

revision = "0043"
down_revision = "0042"

FOLDER = Path(__file__).parents[1]
TABLES = ("camera_image",)
SCOPE = """(SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)"""
ME = "current_setting('care.principal_id', true)"


def upgrade() -> None:
    op.execute((FOLDER / "assist" / "0043.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({SCOPE});
            CREATE POLICY capture ON public.{table} FOR INSERT
                WITH CHECK ({SCOPE} AND actor_id::text = {ME});
        """)


def downgrade() -> None:
    locks = ", ".join(f"public.{table}" for table in TABLES)
    open_all = "\n".join(
        f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY;" for table in TABLES
    )
    op.execute(f"""
        LOCK TABLE {locks} IN ACCESS EXCLUSIVE MODE;
        {open_all}
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.camera_image) THEN
                RAISE EXCEPTION 'Camera images exist. '
                    'Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        DROP TABLE public.camera_image;
    """)
