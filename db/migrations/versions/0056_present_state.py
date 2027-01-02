"""Let four rules look at what is true now.

A unit that was sent to another place gets no second label at the old one. A faulty
device that was put away first can still be replaced. A rate changes from today on,
where today is the day of the centre and not the day in the time zone of the server.
A weekly report about the installation that waited too long is cleared. The project
refuses it after 90 days, and it would hold up every later one.
"""

from pathlib import Path

from alembic import op

revision = "0056"
down_revision = "0055"

FOLDER = Path(__file__).parents[1]
DAY = """coalesce((SELECT timezone(s.timezone, clock_timestamp())::date
                FROM public.site s
                WHERE (s.operator_id, s.id) = ({0}.operator_id, {0}.site_id)), 'infinity')"""
# The file and the function, what it said and what it says now.
CHANGES = (
    (
        "warehouse/0033.sql",
        "check_label_reprint",
        "('EXHAUSTED', 'DISCARDED', 'RETURNED')",
        "('EXHAUSTED', 'DISCARDED', 'RETURNED', 'SENT')",
    ),
    (
        "hardware/0037.sql",
        "change_hardware",
        "step = 'send' AND found_case.sent_at IS NULL AND found_case.settled IS NULL",
        "step = 'send' AND found_case.sent_at IS NULL",
    ),
    (
        "rates/0038.sql",
        "check_rate_change",
        "asked.effective_from < current_date",
        f"asked.effective_from < {DAY.format('asked')}",
    ),
    (
        "rates/0038.sql",
        "check_rate_end",
        "NEW.effective_until < current_date",
        f"NEW.effective_until < {DAY.format('NEW')}",
    ),
    (
        "usage/0045.sql",
        "usage_prepare",
        "    -- Only a week that lies wholly after the switch was turned on.\n",
        """    UPDATE public.usage_report r SET cleared_at = clock_timestamp()
    WHERE r.sent_at IS NULL AND r.cleared_at IS NULL
      AND r.week_start <= (statement_timestamp() AT TIME ZONE 'UTC')::date - 90;
    -- Only a week that lies wholly after the switch was turned on.\n""",
    ),
)


def _written(file: str, name: str, said: str) -> str:
    """The function as its own migration wrote it."""
    text = (FOLDER / file).read_text(encoding="utf-8")
    start = text.index(f"CREATE FUNCTION public.{name}(")
    found = text[start : text.index("\n$$;", start) + 4]
    if found.count(said) != 1:
        raise RuntimeError(f"{name} is not the expected function")
    return found.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    for file, name, said, says in CHANGES:
        op.execute(_written(file, name, said).replace(said, says))


def downgrade() -> None:
    for file, name, said, _ in CHANGES:
        op.execute(_written(file, name, said))
