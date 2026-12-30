"""Keep billing, follow-ups and reports tied to who and what they are about."""

import re
from pathlib import Path

from alembic import op

revision = "0051"
down_revision = "0050"

FOLDER = Path(__file__).parents[1]
BEFORE = {
    "comparison/0012.sql": ("check_comparison_case",),
    "expenses/0022.sql": ("decide_expense",),
    "followup/0023.sql": ("check_follow_up",),
    "digest/0024.sql": ("check_digest", "digest_recipients"),
    "readings/0016.sql": ("works_here",),
}


def upgrade() -> None:
    op.execute((FOLDER / "comparison" / "0051.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
        DROP POLICY own_read ON public.digest_source;
        DROP POLICY own_read ON public.digest_revision;
        DROP POLICY exporter ON public.export_ack;
        DROP TRIGGER next_step_holder ON public.job_lease;
        DROP FUNCTION public.name_lease_holder();
        ALTER TABLE public.job_lease DROP COLUMN taken_by;
        DROP FUNCTION public.digest_superseded(date, integer);
        DROP TRIGGER digest_delivery_made ON public.digest_delivery;
        DROP FUNCTION public.check_digest_delivery();
    """)
    for file, names in BEFORE.items():
        text = (FOLDER / file).read_text(encoding="utf-8")
        for name in names:
            found = re.search(
                rf"CREATE FUNCTION public\.{name}\(.*?\n\$\$;", text, re.DOTALL
            )
            assert found is not None
            op.execute(found[0].replace("CREATE", "CREATE OR REPLACE", 1))
