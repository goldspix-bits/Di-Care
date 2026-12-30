"""What the lots can give when labels belong to patients."""

from app.stock.planning.matching import served


def test_a_patient_takes_the_lot_that_nobody_else_needs() -> None:
    # Three want lot X, which has two. One of them has a label in lot Y as well.
    labels = {"a": {"x": 1, "y": 1}, "b": {"x": 1}, "c": {"x": 1}}
    need = {"a": 1, "b": 1, "c": 1}
    assert served(need, labels, {"x": 2, "y": 1}) == 3
    assert served(need, labels, {"x": 2, "y": 0}) == 2


def test_a_chain_of_patients_moves_up() -> None:
    labels = {"a": {"x": 1, "y": 1}, "b": {"y": 1, "z": 1}, "c": {"x": 1}}
    need = {"a": 1, "b": 1, "c": 1}
    for order in (("a", "b", "c"), ("c", "b", "a"), ("b", "a", "c")):
        room = {"x": 1, "y": 1, "z": 1}
        assert served({one: need[one] for one in order}, labels, room) == 3


def test_neither_labels_nor_sessions_nor_rooms_are_exceeded() -> None:
    assert served({"a": 5}, {"a": {"x": 2}}, {"x": 9}) == 2
    assert served({"a": 1}, {"a": {"x": 2, "y": 3}}, {"x": 9, "y": 9}) == 1
    assert served({"a": 3}, {"a": {"x": 3}}, {"x": 1}) == 1
    assert served({"a": 0, "b": 1}, {"a": {"x": 1}}, {"x": 1}) == 0
