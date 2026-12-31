"""Ask whether something is still true, and not whether it was once.

A dialyzer that reached the limit of the present policy passes no test any more, whatever
its label says. Cover that is over takes nobody's own access away. If one manager cannot
make the report of the week, the next one does. The search in the audit names the
session of a paper sheet, which records a start and an end at once.
"""

from pathlib import Path

from alembic import op

revision = "0057"
down_revision = "0056"

FOLDER = Path(__file__).parents[1]
# The file and the function, what it said and what it says now.
CHANGES = (
    (
        "reuse/0030.sql",
        "check_reuse_release",
        "SELECT p.min_volume_pct INTO least FROM",
        "SELECT CASE WHEN uses < p.max_uses THEN p.min_volume_pct END INTO least FROM",
    ),
    (
        "audit/0026.sql",
        "search_audit",
        "HAVING count(*) = 1",
        "HAVING count(DISTINCT x.session_id) = 1",
    ),
    (
        "access/0028.sql",
        "account_assignments",
        "AND statement_timestamp() < a.expires_at\n",
        """AND statement_timestamp() < a.expires_at
          AND (a.delegated_from IS NULL OR EXISTS (
              SELECT FROM public.assignment o
              JOIN public.cover_grant c
                ON (c.operator_id, c.assignment_id) = (a.operator_id, a.id)
              WHERE (o.operator_id, o.id) = (a.operator_id, a.delegated_from)
                AND o.revoked_at IS NULL AND o.starts_at <= statement_timestamp()
                AND statement_timestamp() < o.expires_at
                AND c.revoked_at IS NULL AND c.starts_at <= statement_timestamp()
                AND statement_timestamp() < c.ends_at))
""",
    ),
    (
        "weekly/0046.sql",
        "weekly_managers",
        """SELECT DISTINCT ON (a.operator_id, a.site_id, coalesce(a.entity_id::text, 'site'))
           p.subject""",
        "SELECT p.subject",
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
