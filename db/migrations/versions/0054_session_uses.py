"""Find the records of one session or one centre at once, also among many centres.

The rules of access compare the number of the centre as text. An index that begins with
the plain number never helps them, so the database read the rows of every centre.
"""

from alembic import op

revision = "0054"
down_revision = "0053"

# What is asked for by its own number, whatever the centre.
NUMBERS = (
    ("care_session_number", "care_session", "id"),
    ("care_session_booking", "care_session", "booking_id"),
    ("care_session_line", "care_session", "batch_id, line"),
    ("follow_up_link", "follow_up", "link_id"),
)
# What is read for a whole centre. The expression is the one of the access rules.
CENTRES = (
    "care_session", "external_booking", "follow_up", "import_batch", "shift_check",
    "stock_movement",
)  # fmt: skip


def upgrade() -> None:
    op.execute("""
        CREATE INDEX serial_use_session ON public.serial_use
            (operator_id, site_id, entity_key, session_id)
    """)
    for name, table, columns in NUMBERS:
        op.execute(f"CREATE INDEX {name} ON public.{table} ({columns})")
    for table in CENTRES:
        op.execute(f"CREATE INDEX {table}_centre ON public.{table} ((site_id::text))")
        # Only now does the database learn how many rows a centre has.
        op.execute(f"ANALYZE public.{table}")


def downgrade() -> None:
    for table in CENTRES:
        op.execute(f"DROP INDEX public.{table}_centre")
    for name, _, _ in NUMBERS:
        op.execute(f"DROP INDEX public.{name}")
    op.execute("DROP INDEX public.serial_use_session")
