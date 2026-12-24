"""Let an auditor search who read or did what."""

from pathlib import Path

from alembic import op

revision = "0026"
down_revision = "0025"

FOLDER = Path(__file__).parents[1]


def upgrade() -> None:
    op.execute((FOLDER / "audit" / "0026.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    # Only the way to look is removed. No row is.
    op.execute("""
        DROP FUNCTION public.search_audit(timestamptz, timestamptz, uuid, text, uuid,
            boolean, timestamptz, text, bigint, integer);
        DROP INDEX public.event_audit_time;
    """)
