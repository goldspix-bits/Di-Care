"""Scope synthetic centre stations and loop revisions."""

from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "centre" / "0005.sql"
    op.execute(schema.read_text(encoding="utf-8"))
    scope = """(SELECT public.scope_active())
        AND operator_id::text = current_setting('care.operator_id', true)
        AND site_id::text = current_setting('care.site_id', true)
        AND entity_key = current_setting('care.entity_id', true)"""
    for table in ("centre_loop", "centre_station"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY scoped_read ON public.{table} FOR SELECT USING ({scope})"
        )
        # FOR SHARE requires UPDATE privilege on a column. Deny all new rows.
        op.execute(
            f"CREATE POLICY scoped_lock ON public.{table} FOR UPDATE "
            f"USING ({scope}) WITH CHECK (false)"
        )


def downgrade() -> None:
    op.drop_table("centre_station", schema="public")
    op.drop_table("centre_loop", schema="public")
    op.execute("DROP FUNCTION public.advance_loop_version()")
