"""Find the dialyzers of a session at once, also after a long history."""

from alembic import op

revision = "0054"
down_revision = "0053"


def upgrade() -> None:
    op.execute("""
        CREATE INDEX serial_use_session ON public.serial_use
            (operator_id, site_id, entity_key, session_id)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX public.serial_use_session")
