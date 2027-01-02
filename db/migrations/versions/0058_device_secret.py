"""Refuse a device secret that can be guessed.

A tablet set up before it had to prove itself registers its secret on the first
look. One under 32 characters, or over 128, is not that secret.
"""

from pathlib import Path

from alembic import op

revision = "0058"
down_revision = "0057"

FOLDER = Path(__file__).parents[1]
# The file and the function, what it said and what it says now.
CHANGES = (
    (
        "identity/0052.sql",
        "device_proven",
        """    IF known.proof_hash IS NULL AND given IS NOT NULL AND known.revoked_at IS NULL THEN
        UPDATE public.sync_device d SET proof_hash = given
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device)
          AND d.proof_hash IS NULL;
        -- A new statement, so it sees who was faster.
        SELECT d.* INTO known FROM public.sync_device d
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device);
    END IF;
    RETURN known.proof_hash IS NOT DISTINCT FROM given
        OR known.proof_hash IS NULL AND known.revoked_at IS NOT NULL;""",
        """    -- Under 32 characters it can be guessed, so it never becomes the proof.
    IF known.proof_hash IS NULL AND given IS NOT NULL AND known.revoked_at IS NULL
        AND length(proof) BETWEEN 32 AND 128 THEN
        UPDATE public.sync_device d SET proof_hash = given
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device)
          AND d.proof_hash IS NULL;
        -- A new statement, so it sees who was faster.
        SELECT d.* INTO known FROM public.sync_device d
        WHERE (d.operator_id, d.device_id) = (known.operator_id, device);
    END IF;
    RETURN coalesce(length(proof) BETWEEN 32 AND 128, false)
        AND known.proof_hash IS NOT DISTINCT FROM given
        OR known.proof_hash IS NULL AND known.revoked_at IS NOT NULL;""",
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
