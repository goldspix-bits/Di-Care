"""Add scoped external booking identity."""

from pathlib import Path

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    schema = Path(__file__).parents[1] / "roster" / "0004.sql"
    op.execute(schema.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.drop_table("external_booking", schema="public")
