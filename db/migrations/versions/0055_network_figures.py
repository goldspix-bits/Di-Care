"""Keep the figures of each centre ready for the pages of the head office."""

from pathlib import Path

from alembic import op

revision = "0055"
down_revision = "0054"


def upgrade() -> None:
    folder = Path(__file__).parents[1]
    op.execute((folder / "network" / "0055.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    # The figures can be made again, so nothing is lost.
    op.execute("""
        DROP FUNCTION public.network_due(text, integer);
        DROP FUNCTION public.network_figures(text, text, text);
        DROP TABLE public.network_figure;
    """)
