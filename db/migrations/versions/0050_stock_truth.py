"""Offer only stock that is there, and correct only what was counted last."""

import importlib.util
import re
from pathlib import Path

from alembic import op

revision = "0050"
down_revision = "0049"

FOLDER = Path(__file__).parents[1]
BEFORE = {
    "counts/0011.sql": (
        "check_count_line",
        "check_count_snapshot",
        "check_snapshot_movement",
    ),
    "availability/0017.sql": ("check_reservation", "check_stock_close"),
    "decisions/0021.sql": (
        "require_current_case",
        "decide_adjustment",
        "same_hand",
    ),
}


def _lot_stock(text: str) -> str:
    """The same view, with the held labels and small shortages of each lot.

    Whoever adds a reservation back needs them. A view of its own, because the columns
    of the first one belong to its published version.
    """
    start = text.index("CREATE OR REPLACE VIEW public.lot_availability")
    view = text[start : text.index("\n) s;", start) + 5]
    last = "ELSE 0 END AS usable\nFROM ("
    if view.count(last) != 1:
        raise RuntimeError("The view is not the expected one")
    return view.replace(last, "ELSE 0 END AS usable, s.absent\nFROM (").replace(
        "CREATE OR REPLACE VIEW public.lot_availability", "CREATE VIEW public.lot_stock"
    )


def _order_counts(cutoff: str) -> None:
    """The owner may be an ordinary login, and then the rules of each row hold for it."""
    for table in ("count_snapshot", "observation"):
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        ALTER TABLE public.count_snapshot DISABLE TRIGGER count_snapshot_immutable;
        UPDATE public.count_snapshot s SET cutoff = {cutoff}
        FROM public.observation o
        WHERE (o.operator_id, o.event_id) = (s.operator_id, s.event_id)
          AND s.cutoff <> {cutoff};
        ALTER TABLE public.count_snapshot ENABLE TRIGGER count_snapshot_immutable
    """)
    for table in ("count_snapshot", "observation"):
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    text = (FOLDER / "counts" / "0050.sql").read_text(encoding="utf-8")
    op.execute(text)
    op.execute(_lot_stock(text))
    # A clock that ran ahead would keep an earlier count newer than a recount. What it
    # said stays in the event.
    _order_counts("least(o.occurred_at, o.received_at)")


def downgrade() -> None:
    _order_counts("o.occurred_at")
    op.execute("DROP INDEX public.serial_unit_held, public.count_line_lot")
    for file, names in BEFORE.items():
        text = (FOLDER / file).read_text(encoding="utf-8")
        for name in names:
            found = re.search(
                rf"CREATE FUNCTION public\.{name}\(.*?\n\$\$;", text, re.DOTALL
            )
            assert found is not None
            op.execute(found[0].replace("CREATE", "CREATE OR REPLACE", 1))
    # The revision of the view knows how to write it.
    path = Path(__file__).with_name("0021_stock_decisions.py")
    spec = importlib.util.spec_from_file_location("stock_decisions", path)
    assert spec is not None and spec.loader is not None
    earlier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(earlier)
    op.execute(earlier._availability(only_open=True))
    op.execute("DROP VIEW public.lot_stock")
