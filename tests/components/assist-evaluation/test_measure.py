import json
from pathlib import Path

import pytest

from app.assist.gateway import StandIn, dot, hide
from tools.assist.__main__ import load, measure


def pack(folder: Path) -> None:
    count = {"lot": "L-1", "quantity": "12", "unit": "box"}
    paper = {
        "document_ref": "D-1", "supplier": None, "lot": "L-1",
        "expires_on": "2027-01-31", "quantity": "10",
    }  # fmt: skip
    said = {**paper, "supplier": "Somebody", "quantity": "100", "lot": None}
    (folder / "a.png").write_bytes(hide(dot(), "stock_count", dict(count)))
    (folder / "b.png").write_bytes(hide(dot(), "supplier_document", dict(said)))
    (folder / "c.png").write_bytes(dot())
    rows = [
        dict(split="tuning", file="a.png", kind="stock_count", fields=count),
        dict(split="tuning", file="b.png", kind="supplier_document", fields=paper),
        dict(split="tuning", file="c.png", kind="stock_count", fields=count),
        # Never opened, because the file does not even exist.
        dict(split="sealed", file="d.png", kind="stock_count", fields=count),
    ]
    text = "\n".join(json.dumps(row) for row in rows)
    (folder / "cases.ndjson").write_text(text, encoding="utf-8")


def test_wrong_invented_and_missing_values_are_told_apart(tmp_path: Path) -> None:
    pack(tmp_path)
    report = measure(StandIn(), load(tmp_path, "tuning"))
    assert report["cases"] == 3
    assert report["pictures"]["stock_count"] == {"read": 1, "unreadable": 1}
    assert report["fields"]["stock_count.quantity"] == {"right": 1, "left_out": 1}
    fields = {
        name.split(".")[1]: count
        for name, count in report["fields"].items()
        if name.startswith("supplier_document")
    }
    assert fields == {
        "document_ref": {"right": 1},
        "supplier": {"invented": 1},
        "lot": {"left_out": 1},
        "expires_on": {"right": 1},
        "quantity": {"wrong": 1},
    }


def test_a_picture_outside_the_pack_is_refused(tmp_path: Path) -> None:
    pack(tmp_path)
    row = dict(split="x", file="../a.png", kind="label", fields={"serial": "S"})
    (tmp_path / "cases.ndjson").write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError):
        load(tmp_path, "x")
    with pytest.raises(ValueError):
        load(tmp_path, "nothing")
