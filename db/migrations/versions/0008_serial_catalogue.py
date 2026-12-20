"""Scoped serial catalogue and immutable goods receipts."""

from pathlib import Path

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "catalogue" / "0008.sql").read_text(
            encoding="utf-8"
        )
    )


def downgrade() -> None:
    for table in (
        "recipe_component",
        "kit_recipe",
        "serial_unit",
        "lot_receipt",
        "stock_lot",
        "receipt_line",
        "goods_receipt",
        "unit_conversion",
        "stock_item",
    ):
        op.drop_table(table, schema="public")
    for function in (
        "check_receipt_conversion",
        "check_lot_allocation",
        "check_warehouse_label",
        "reject_catalogue_change",
    ):
        op.execute(f"DROP FUNCTION public.{function}()")
