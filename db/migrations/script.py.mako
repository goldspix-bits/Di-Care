""" ${message} """

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}


def upgrade() -> None:
    raise NotImplementedError("Implement the allocated migration")


def downgrade() -> None:
    raise NotImplementedError("Implement the rollback")
