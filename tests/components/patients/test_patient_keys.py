"""Patient references are sealed per operator, per row and per key."""

import json
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import pytest
from pydantic import ValidationError

from app.patients import __main__ as command
from app.patients.__main__ import add_key, new_key
from app.patients.keys import SEALED, PatientKeyError, PatientKeys, load_keys
from app.roster.preview import ImportContext, preview_csv

A, B, BATCH = UUID(int=1), UUID(int=2), UUID(int=3)
FIRST, SECOND, LOOKUP, ELSEWHERE = (new_key() for _ in range(4))
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


def keys(current: str = "one", **own: Any) -> PatientKeys:
    ring: dict[str, Any] = {
        "current": current,
        "keys": {"one": FIRST, "two": SECOND},
        "lookup": LOOKUP,
    }
    other = {"current": "one", "keys": {"one": ELSEWHERE}}
    return PatientKeys.model_validate_json(
        json.dumps({"operators": {str(A): ring | own, str(B): other}})
    )


def test_a_reference_opens_only_where_it_was_sealed() -> None:
    ring = keys()
    sealed = ring.seal(A, BATCH, 1, "MRN-1")
    assert sealed.startswith(SEALED + "one:") and "MRN" not in sealed
    assert ring.open(A, BATCH, 1, sealed) == "MRN-1"
    assert sealed != ring.seal(A, BATCH, 1, "MRN-1")
    for operator, batch, line in ((A, BATCH, 2), (A, B, 1), (B, BATCH, 1)):
        with pytest.raises(PatientKeyError):
            ring.open(operator, batch, line, sealed)
    for broken in (sealed[:-4], sealed + "!", SEALED, SEALED + "three:AAAA"):
        with pytest.raises(PatientKeyError):
            ring.open(A, BATCH, 1, broken)
    with pytest.raises(PatientKeyError):
        PatientKeys().open(A, BATCH, 1, sealed)


def test_an_old_key_still_opens_after_a_change() -> None:
    old = keys().seal(A, BATCH, 1, "MRN-1")
    ring = keys("two")
    assert ring.open(A, BATCH, 1, old) == "MRN-1"
    assert not ring.is_current(A, old)
    assert ring.is_current(A, ring.seal(A, BATCH, 1, "MRN-1"))


def test_without_a_key_nothing_can_be_stored() -> None:
    marker, file = "MARKER-7f3a", UUID(int=9)
    # No key file at all, and a file in which this operator is missing.
    others = PatientKeys(operators={B: keys().operators[B]})
    for ring in (PatientKeys(), others):
        stores: tuple[Callable[[], object], ...] = (
            partial(ring.seal, A, BATCH, 1, marker),
            partial(ring.seal_file, A, file, marker.encode()),
            partial(ring.patient_id, A, marker),
            partial(ring.mark, A, marker),
        )
        for store in stores:
            with pytest.raises(PatientKeyError) as caught:
                store()
            assert marker not in str(caught.value)


def test_only_the_local_demonstration_stores_without_a_key(tmp_path: Path) -> None:
    demo = PatientKeys(synthetic=True)
    assert demo.seal(A, BATCH, 1, "MRN-1") == "MRN-1"
    assert demo.seal_file(A, BATCH, b"x") == b"x"
    # A key is used there too, if the operator has one.
    assert (
        keys()
        .model_copy(update={"synthetic": True})
        .seal(A, BATCH, 1, "MRN-1")
        .startswith(SEALED)
    )
    # A file of keys can never switch the protection off.
    path = tmp_path / "keys.json"
    path.write_text('{"operators": {}, "synthetic": true}')
    with pytest.raises(ValueError):
        load_keys(str(path))


def test_a_file_opens_only_as_itself() -> None:
    ring, file = keys(), UUID(int=9)
    content = b"\xff\xd8\xff" + bytes(range(256)) * 40
    sealed = ring.seal_file(A, file, content)
    assert sealed.startswith(b"enc:v1:one:") and content[:64] not in sealed
    assert ring.open_file(A, file, sealed) == content
    assert keys("two").open_file(A, file, sealed) == content
    flipped = sealed[:-1] + bytes([sealed[-1] ^ 1])
    unknown = keys(current="two", keys={"two": SECOND})
    for where, operator, name, stored in (
        (ring, B, file, sealed),
        (ring, A, BATCH, sealed),
        (ring, A, file, flipped),
        (ring, A, file, sealed[:20]),
        (ring, A, file, b"enc:v1:\xff:" + sealed[11:]),
        (unknown, A, file, sealed),
        (PatientKeys(), A, file, sealed),
    ):
        with pytest.raises(PatientKeyError) as caught:
            where.open_file(operator, name, stored)
        assert "\\xff\\xd8" not in str(caught.value)


def test_only_a_lookup_key_changes_the_numbers_of_patients() -> None:
    plain, named = uuid5(A, "patient:MRN-1"), keys(lookup=None)
    demo = PatientKeys(synthetic=True)
    assert demo.patient_id(A, "MRN-1") == plain == named.patient_id(A, "MRN-1")
    assert named.mark(A, "f") == "f"
    keyed = keys().patient_id(A, "MRN-1")
    assert keyed not in (plain, keys().patient_id(A, "MRN-2"))
    assert keyed == keys("two").patient_id(A, "MRN-1")
    assert len(keys().mark(A, "f")) == 64


@pytest.mark.parametrize(
    "own",
    [
        {"current": "three"},
        {"lookup": FIRST},
        {"lookup": ELSEWHERE},
        {"keys": {"one": "c2hvcnQ="}},
        {"keys": {"one": FIRST, "Two:": SECOND}},
        {"secret": "x"},
    ],
)
def test_a_wrong_key_file_stops_the_start_and_shows_no_key(
    own: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError) as caught:
        keys(**own)
    assert not any(key in str(caught.value) for key in (FIRST, SECOND, ELSEWHERE))
    shown = repr(keys()) + repr(keys().operators[A])
    assert not any(key in shown for key in (FIRST, SECOND, LOOKUP, ELSEWHERE))


def test_a_register_cannot_send_something_that_looks_sealed() -> None:
    context = ImportContext(A, BATCH, None, "S", "register")
    row = f"B-1,S,2026-09-07,AM,{SEALED}one:AAAA,HD,PAYER\n"
    (problem,) = preview_csv(context, (HEADER + row).encode()).rejected
    assert problem.field == "patient_ref"


def test_the_key_file_grows_and_never_loses_a_key(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    assert load_keys(None) == PatientKeys()
    add_key(path, A, "one", lookup=True)
    sealed = load_keys(str(path)).seal(A, BATCH, 1, "MRN-1")
    number = load_keys(str(path)).patient_id(A, "MRN-1")
    add_key(path, A, "two", lookup=False)
    add_key(path, B, "one", lookup=False)
    ring = load_keys(str(path))
    assert ring.operators[A].current == "two"
    assert ring.open(A, BATCH, 1, sealed) == "MRN-1"
    assert ring.patient_id(A, "MRN-1") == number
    before = path.read_bytes()
    for name, lookup in (("one", False), ("three", True)):
        with pytest.raises(SystemExit):
            add_key(path, A, name, lookup)
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_the_count_never_takes_an_unsealed_record_for_a_sealed_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "keys.json"
    add_key(path, A, "open", lookup=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")
    counts = {("file", ""): 2, ("file", "gone"): 1, ("file", "open"): 3}
    monkeypatch.setattr(command, "status", lambda engine, operator: counts)
    monkeypatch.setattr("sys.argv", ["patients", "status", str(path), str(A)])
    command.main()
    assert capsys.readouterr().out.splitlines() == [
        "file: 2 (NOT SEALED)",
        "file, key gone: 1 (THIS KEY IS MISSING)",
        "file, key open: 3",
    ]
