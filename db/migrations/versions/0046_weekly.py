"""Let a job find the places that need a weekly report."""

from pathlib import Path

from alembic import op

revision = "0046"
down_revision = "0045"


def upgrade() -> None:
    folder = Path(__file__).parents[1]
    op.execute((folder / "weekly" / "0046.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("DROP FUNCTION public.weekly_managers(text)")
