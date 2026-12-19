from hashlib import sha256
from uuid import UUID

import pytest

from app.roster.preview import ImportContext, PreviewError, preview_csv

HEADER = b"source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
CONTEXT = ImportContext(
    operator_id=UUID(int=1),
    site_id=UUID(int=2),
    entity_id=UUID(int=3),
    site_code="SYN_SITE",
    source="register",
)
ROW = b"B1,SYN_SITE,2026-12-19,A,P1,SYN_SERVICE,SYN_PAYER\n"


def test_six_corrected_rows_preview_identically() -> None:
    content = HEADER + b"".join(
        ROW.replace(b"B1", f"B{i}".encode()) for i in range(1, 7)
    )
    result = preview_csv(CONTEXT, content)
    assert result == preview_csv(CONTEXT, content)
    assert result.checksum == sha256(content).hexdigest()
    assert result.expected == len(result.accepted) == 6
    assert not result.rejected and not result.duplicates
    assert len({row.key for row in result.accepted}) == 6


def test_wrong_site_date_and_conflicting_duplicates_have_row_errors() -> None:
    content = (
        HEADER
        + ROW
        + ROW.replace(b",P1,", b",P2,")
        + ROW.replace(b"B1,SYN_SITE", b"B2,OTHER_SITE")
        + ROW.replace(b"B1", b"B3").replace(b"2026-12-19", b"19/12/2026")
    )
    result = preview_csv(CONTEXT, content)
    assert not result.accepted
    assert [(error.line, error.code) for error in result.rejected] == [
        (2, "conflicting_duplicate"),
        (3, "conflicting_duplicate"),
        (4, "wrong_site"),
        (5, "invalid_service_date"),
    ]


def test_identical_duplicates_count_once() -> None:
    result = preview_csv(CONTEXT, HEADER + ROW + ROW)
    assert result.expected == 2
    assert len(result.accepted) == 1
    assert result.duplicates == (3,)


@pytest.mark.parametrize(
    ("content", "checksum", "code"),
    [
        (HEADER + ROW, "0" * 64, "checksum_mismatch"),
        (b"bad,header\n" + ROW, None, "invalid_header"),
        (HEADER + b'B1,"unclosed\n', None, "invalid_csv"),
    ],
)
def test_bad_files_raise_stable_errors(
    content: bytes, checksum: str | None, code: str
) -> None:
    with pytest.raises(PreviewError, match=code):
        preview_csv(CONTEXT, content, checksum)
