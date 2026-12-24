"""Judge every start by the last readings and the current policy of its loop."""

from pathlib import Path

from alembic import op

revision = "0027"
down_revision = "0026"

FOLDER = Path(__file__).parents[1]


def upgrade() -> None:
    op.execute((FOLDER / "checks" / "0027.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER start_evidence ON public.care_session;
        DROP FUNCTION public.check_start_evidence();
        DROP FUNCTION public.loop_checks_current(uuid, uuid, text, uuid);
    """)
