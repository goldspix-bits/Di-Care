"""End access with its role, and know which device sends what."""

import re
from pathlib import Path

from alembic import op

revision = "0052"
down_revision = "0051"

FOLDER = Path(__file__).parents[1]
BEFORE = {
    "identity/0014.sql": "scope_active",
    "sync/0020.sql": "check_sync_change",
}


def upgrade() -> None:
    op.execute((FOLDER / "identity" / "0052.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
        LOCK TABLE public.sync_device IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE public.sync_device NO FORCE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.sync_device WHERE proof_hash IS NOT NULL) THEN
                RAISE EXCEPTION 'Devices have a proof. Repair forward or restore a snapshot';
            END IF;
        END
        $$;
        ALTER TABLE public.sync_device FORCE ROW LEVEL SECURITY;
        DROP FUNCTION public.device_proven(uuid, text);
        DROP TRIGGER sync_device_proof ON public.sync_device;
        DROP FUNCTION public.keep_device_proof();
        ALTER TABLE public.sync_device DROP COLUMN proof_hash;
    """)
    for file, name in BEFORE.items():
        text = (FOLDER / file).read_text(encoding="utf-8")
        found = re.search(
            rf"CREATE (OR REPLACE )?FUNCTION public\.{name}\(.*?\n\$\$;",
            text,
            re.DOTALL,
        )
        assert found is not None
        op.execute(re.sub("^CREATE (OR REPLACE )?", "CREATE OR REPLACE ", found[0]))
