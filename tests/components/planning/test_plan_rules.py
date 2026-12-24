from decimal import Decimal

from app.stock.planning.service import _short


def test_an_unknown_stock_is_never_shown_as_enough() -> None:
    assert _short(Decimal(6), None) is None
    assert _short(Decimal(6), Decimal("4.5")) == "1.5"
    assert _short(Decimal(6), Decimal(9)) == "0"
