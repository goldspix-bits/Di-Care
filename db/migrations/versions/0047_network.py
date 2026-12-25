"""Let administrators give the read-only role of the head office."""

from alembic import op

revision = "0047"
down_revision = "0046"

BEFORE = (
    "capture", "technician", "stores", "billing", "release", "auditor", "warehouse",
    "checker", "approver", "manager", "medical", "admin",
)  # fmt: skip


def _allow(roles: tuple[str, ...]) -> None:
    named = ", ".join(f"'{role}'" for role in roles)
    op.execute(
        "ALTER TABLE public.access_request"
        " DROP CONSTRAINT access_request_relation_check,"
        f" ADD CONSTRAINT access_request_relation_check CHECK (relation IN ({named}))"
    )


def upgrade() -> None:
    _allow((*BEFORE, "headoffice"))


def downgrade() -> None:
    # Fails while a request for this role exists. Its history is never dropped.
    _allow(BEFORE)
