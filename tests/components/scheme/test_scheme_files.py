from uuid import UUID

import pytest

from app.finance.scheme.files import COLUMNS, MAX_ROWS, Wrong, read_extract
from app.finance.scheme.policy import SchemeIntake

INTAKE = SchemeIntake(
    operator_id=UUID(int=1), site_id=UUID(int=2), entity_id=UUID(int=3),
    source="portal", scheme="PM-JAY", state="KA", entity_ref="HOSP-1",
    officers=(UUID(int=4),),
)  # fmt: skip
ROW = (
    "PM-JAY,KA,HOSP-1,2026-11-01,2026-11-30,CLM-1,2026-11-03,HD-01,"
    "1500.50,INR,Under process,2026-12-02T10:00:00+05:30"
)


def sheet(*rows: str) -> bytes:
    return "\n".join((",".join(COLUMNS), *rows)).encode()


def test_a_file_is_read_as_the_source_gave_it() -> None:
    second = ROW.replace("CLM-1", "CLM-2").replace("1500.50,INR", ",")
    found = read_extract(b"\xef\xbb\xbf" + sheet(ROW, second), INTAKE)
    assert [str(found.period_from), str(found.period_to)] == [
        "2026-11-01",
        "2026-11-30",
    ]
    assert [r["amount_minor"] for r in found.rows] == [150_050, None]
    assert found.rows[0]["official_status"] == "Under process"
    assert found.rows[0]["status_at"].utcoffset().total_seconds() == 19_800


@pytest.mark.parametrize(
    ("content", "reason", "line"),
    [
        (b"\xff\xfe", "not_a_csv_file", None),
        (b"", "wrong_columns", 1),
        # A file with more than the agreed fields is not taken.
        (
            sheet(ROW).replace(b"status_at\n", b"status_at,patient_name\n"),
            "wrong_columns",
            1,
        ),
        (sheet(), "no_rows", None),
        (sheet(ROW + ",x"), "wrong_columns", 2),
        (sheet(ROW.replace("HOSP-1", "HOSP-2")), "wrong_entity", 2),
        (sheet(ROW.replace("KA", "TN")), "wrong_state", 2),
        (sheet(ROW.replace("PM-JAY", "OTHER")), "wrong_scheme", 2),
        (sheet(ROW, ROW), "claim_twice", 3),
        (
            sheet(ROW, ROW.replace("CLM-1", "C-2").replace("11-30", "11-29")),
            "wrong_period",
            3,
        ),
        (sheet(ROW.replace("+05:30", "")), "wrong_value", 2),
        (sheet(ROW.replace("INR", "USD")), "wrong_value", 2),
        (sheet(ROW.replace("1500.50", "1,5")), "wrong_columns", 2),
        (sheet(ROW.replace("2026-11-03", "3/11/2026")), "wrong_value", 2),
        (sheet(*[ROW] * (MAX_ROWS + 1)), "too_many_rows", None),
    ],
    # Without the files themselves, because Windows limits the length of a name.
    ids=lambda value: "file" if isinstance(value, bytes) else str(value),
)
def test_a_bad_file_says_why(content: bytes, reason: str, line: int | None) -> None:
    with pytest.raises(Wrong) as caught:
        read_extract(content, INTAKE)
    assert (caught.value.reason, caught.value.line) == (reason, line)
