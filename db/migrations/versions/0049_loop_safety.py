"""Close the gaps that a review of holds, writer contact and releases found."""

import re
from pathlib import Path

from alembic import op

revision = "0049"
down_revision = "0048"

FOLDER = Path(__file__).parents[1]
BEFORE = {
    "writer/0015.sql": ("check_hold_change", "set_writer_lease"),
    "readings/0016.sql": ("judge_reading", "release_loop"),
}


def upgrade() -> None:
    op.execute((FOLDER / "loops" / "0049.sql").read_text(encoding="utf-8"))
    # A hold that a reading caused was reported by whoever took that reading.
    op.execute("""
        ALTER TABLE public.loop_hold DISABLE TRIGGER hold_change;
        UPDATE public.loop_hold h SET acting_for = r.acting_for
        FROM public.asset_reading r
        WHERE (r.operator_id, r.id) = (h.operator_id, h.id)
          AND r.acting_for IS NOT NULL;
        ALTER TABLE public.loop_hold ENABLE TRIGGER hold_change;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.loop_hold
                       WHERE acting_for IS NOT NULL OR recorded_by IS NOT NULL)
                OR EXISTS (SELECT FROM public.writer_contact
                           WHERE proof_hash IS NOT NULL) THEN
                RAISE EXCEPTION 'Holds name more people, or a writer has a proof. '
                    'Repair forward or restore a snapshot' USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    for file, names in BEFORE.items():
        text = (FOLDER / file).read_text(encoding="utf-8")
        for name in names:
            found = re.search(
                rf"CREATE FUNCTION public\.{name}\(.*?\n\$\$;", text, re.DOTALL
            )
            assert found is not None
            op.execute(found[0].replace("CREATE", "CREATE OR REPLACE", 1))
    op.execute("""
        DROP TRIGGER hold_cover ON public.loop_hold;
        DROP FUNCTION public.name_hold_cover();
        ALTER TABLE public.loop_hold DROP COLUMN acting_for, DROP COLUMN recorded_by,
            DROP COLUMN recorded_for;
        ALTER TABLE public.writer_contact DROP COLUMN proof_hash;
    """)
