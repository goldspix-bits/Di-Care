"""Keep the figures of each centre ready for the pages of the head office."""

from pathlib import Path

from alembic import op

revision = "0055"
down_revision = "0054"


FOLDER = Path(__file__).parents[1]
# Every rule asks whether the scope is active, so this has to use the key.
AS_TEXT = """a.operator_id::text = current_setting('care.operator_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)"""
BY_KEY = """a.operator_id = nullif(current_setting('care.operator_id', true), '')::uuid
          AND a.id = nullif(current_setting('care.assignment_id', true), '')::uuid"""


def _scope_active() -> str:
    """The function as 0052 wrote it."""
    text = (FOLDER / "identity" / "0052.sql").read_text(encoding="utf-8")
    start = text.index("CREATE OR REPLACE FUNCTION public.scope_active()")
    found = text[start : text.index("$$;", start) + 3]
    if found.count(AS_TEXT) != 1:
        raise RuntimeError("The function of 0052 is not the expected one")
    return found


def upgrade() -> None:
    op.execute((FOLDER / "network" / "0055.sql").read_text(encoding="utf-8"))
    op.execute(_scope_active().replace(AS_TEXT, BY_KEY))


def downgrade() -> None:
    # The figures can be made again, so nothing is lost.
    op.execute("""
        DROP FUNCTION public.network_due(text, integer);
        DROP FUNCTION public.network_figures(text, text, text, boolean);
        DROP TABLE public.network_figure;
        DROP POLICY owner_select ON public.event_audit;
    """)
    op.execute(_scope_active())
