"""Record the supported wire contract version."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    versions = op.create_table(
        "contract_version",
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
    )
    op.bulk_insert(versions, [{"version": 1}])


def downgrade() -> None:
    op.drop_table("contract_version")
