"""Add immutable synthetic service rate revisions."""

from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "finance" / "0007.sql"
    op.execute(schema.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.drop_table("service_rate", schema="public")
    op.execute("DROP FUNCTION public.reject_service_rate_change()")
