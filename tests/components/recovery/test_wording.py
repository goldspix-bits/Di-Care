"""PostgreSQL drops needless brackets when it restores a rule. Only those are equal."""

import pytest

from tools.recovery.compare import plain


@pytest.mark.parametrize(
    ("written", "restored"),
    [
        ("(((a = b) AND (c = d)) AND (e = f))", "((a = b) AND (c = d) AND (e = f))"),
        ("((a = b) AND ((c = d) AND (e = f)))", "((a = b) AND (c = d) AND (e = f))"),
        ("(((a) OR (b)) OR (c))", "((a) OR (b) OR (c))"),
        (
            "EXISTS (SELECT 1 FROM t WHERE (((a = b) AND (c = d)) AND (e = f)))",
            "EXISTS (SELECT 1 FROM t WHERE ((a = b) AND (c = d) AND (e = f)))",
        ),
        ("((((a) AND (b)) AND (c)) AND (d))", "((a) AND (b) AND (c) AND (d))"),
    ],
)
def test_nested_groups_of_one_operator_are_the_same_rule(
    written: str, restored: str
) -> None:
    assert plain(written) == plain(restored)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("((a) AND ((b) OR (c)))", "(((a) AND (b)) OR (c))"),
        ("((a) AND ((b) OR (c)))", "((a) AND (b) OR (c))"),
        ("((a) OR ((b) AND (c)) AND (d))", "((a) OR (b) OR (c) AND (d))"),
        ("((a) AND (NOT ((b) AND (c))))", "((a) AND (NOT (b) AND (c)))"),
        ("((a) AND (b))", "(a)"),
        ("(a = '((x) AND (y)) AND (z)')", "(a = '(x) AND (y) AND (z)')"),
        ("(a = 'it''s ((x) AND (y)) AND')", "(a = 'it''s (x) AND (y) AND')"),
        ('("((x) AND (y))" AND (z))', '("(x) AND (y)" AND (z))'),
        (
            "((a) AND (SELECT (b) AND (c)))",
            "((a) AND SELECT (b) AND (c))",
        ),
    ],
)
def test_every_other_change_is_still_seen(one: str, other: str) -> None:
    assert plain(one) != plain(other)
