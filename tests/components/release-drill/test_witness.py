"""The checklist may never look as if somebody had already signed it."""

import pytest

from tools.ci.services.witness import STEPS, checklist


def test_the_witness_part_stays_empty() -> None:
    text = checklist({"Release": "event-1"}, "abc123")
    assert "Status: PENDING" in text
    assert "| Release | event-1 |" in text and "Revision: abc123" in text
    assert text.count("| | |") == len(STEPS)
    for label in ("Name of the witness:", "Role:", "Date and signature:"):
        assert label in text.splitlines()


@pytest.mark.parametrize(
    ("evidence", "revision"), [({}, "abc"), ({"Release": ""}, "abc"), ({"a": "b"}, "")]
)
def test_missing_evidence_makes_no_checklist(
    evidence: dict[str, str], revision: str
) -> None:
    with pytest.raises(ValueError, match="no complete evidence"):
        checklist(evidence, revision)
