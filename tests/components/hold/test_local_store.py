"""The device keeps a hold through a crash, a restart and a lost connection."""

import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from devices.hold.store import Answer, Centre, Policy, Store, StoreUnavailable

ROOT = Path(__file__).parents[3]
KEY, OTHER_KEY = bytes([7]) * 32, bytes([8]) * 32
DEVICE, LOOP, OTHER_LOOP = (UUID(int=i) for i in (70, 60, 61))
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
LIMIT = Policy("lab-1", "tds", "ppm", "50", NOW + timedelta(days=1))


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "device.db"


@pytest.fixture
def store(path: Path) -> Iterator[Store]:
    with Store.create(path, KEY, DEVICE) as created:
        created.set_policy(LIMIT)
        yield created


def answer(loop: UUID = LOOP, readiness: str = "released", age: float = 0) -> Answer:
    return Answer(loop, readiness, 30.0, received=100.0 - age)


def read(store: Store, value: str, loop: UUID = LOOP, unit: str = "ppm") -> UUID:
    return store.record(loop, "tds", value, unit, NOW).reading_id


def may_start(store: Store, given: Answer | None, loop: UUID = LOOP) -> bool:
    return store.may_start(loop, given, now=NOW, clock=100.0)


def test_start_needs_a_current_answer_from_the_server(store: Store) -> None:
    assert may_start(store, answer())
    assert not may_start(store, None)
    assert not may_start(store, answer(age=30))
    assert not may_start(store, answer(age=-1))
    assert not may_start(store, answer(OTHER_LOOP))
    for readiness in ("held", "stale", "unknown", "anything"):
        assert not may_start(store, answer(readiness=readiness))


def test_hold_survives_a_restart_and_a_normal_reading(path: Path, store: Store) -> None:
    held = store.record(LOOP, "tds", "50.000001", "ppm", NOW)
    assert held.judgement == "over"
    store.close()
    with Store.open(path, KEY) as reopened:
        assert reopened.device_id == DEVICE
        assert reopened.record(LOOP, "tds", "12", "ppm", NOW).judgement == "normal"
        assert not may_start(reopened, answer())
        assert may_start(reopened, answer(OTHER_LOOP), OTHER_LOOP)
        assert [h.hold_id for h in reopened.unpublished()] == [held.reading_id]


def test_the_limit_itself_is_allowed(store: Store) -> None:
    assert store.record(LOOP, "tds", "50.0", "ppm", NOW).judgement == "normal"
    assert may_start(store, answer())


def test_a_reading_without_a_usable_policy_is_kept_and_blocks(store: Store) -> None:
    assert store.record(LOOP, "tds", "10", "mS/cm", NOW).judgement == "unjudged"
    assert not may_start(store, answer()) and may_start(
        store, answer(OTHER_LOOP), OTHER_LOOP
    )
    assert store.pending(LOOP) == 1 and store.unpublished() == ()
    # Another kind of reading says nothing about this one.
    assert store.record(LOOP, "chlorine", "0", "ppm", NOW).judgement == "unjudged"
    assert store.record(LOOP, "tds", "10", "ppm", NOW).judgement == "normal"
    assert not may_start(store, answer())
    store.set_policy(Policy("lab-1", "chlorine", "ppm", "0.1", LIMIT.valid_until))
    assert store.record(LOOP, "chlorine", "0", "ppm", NOW).judgement == "normal"
    assert may_start(store, answer()) and store.pending(LOOP) == 0


def test_an_expired_policy_judges_nothing(store: Store) -> None:
    late = LIMIT.valid_until
    assert store.record(LOOP, "tds", "10", "ppm", late).judgement == "unjudged"
    assert not store.may_start(LOOP, answer(), now=late, clock=100.0)


def test_a_loop_without_any_policy_cannot_start(tmp_path: Path) -> None:
    with Store.create(tmp_path / "new.db", KEY, DEVICE) as empty:
        assert not may_start(empty, answer())


def test_only_a_release_named_by_the_server_clears_a_hold(store: Store) -> None:
    first, second = read(store, "61"), read(store, "62")
    with pytest.raises(ValueError):
        store.apply_released([first])  # The server has never seen it.
    store.accept(first)
    store.accept(first)
    assert store.shown_holds(LOOP) == (first,)
    store.apply_released([uuid4()])
    store.apply_released([first])
    assert not may_start(store, answer())
    store.accept(second)
    assert store.pending(LOOP) == 0 and not may_start(store, answer())
    store.apply_released([first, second])
    assert may_start(store, answer())


def test_a_device_belongs_to_one_centre(path: Path, store: Store) -> None:
    assert store.centre is None
    first = Centre(UUID(int=1), UUID(int=3), UUID(int=5))
    store.bind(first)
    store.bind(first)
    with pytest.raises(ValueError):
        store.bind(Centre(UUID(int=1), UUID(int=4), None))
    proof = store.proof
    store.close()
    with Store.open(path, KEY) as reopened:
        assert (reopened.centre, reopened.proof) == (first, proof)
        assert len(proof) == 64 and reopened.proof_hash != proof
        with pytest.raises(Exception, match="cannot"):
            reopened.connection.execute("UPDATE centre SET site_id = 'x'")


def test_what_waits_is_counted_at_one_moment(store: Store) -> None:
    read(store, "61")
    store.record(LOOP, "tds", "10", "mS/cm", NOW)
    asked: list[str] = []
    store.connection.set_trace_callback(asked.append)
    assert store.pending(LOOP) == 2
    # Between two questions another reading could settle one and need the other.
    assert len(asked) == 1


def test_the_file_refuses_to_forget(store: Store) -> None:
    held = read(store, "61")
    for sql in (
        "DELETE FROM hold",
        "DELETE FROM reading",
        "UPDATE hold SET released_at = 'now'",
        "UPDATE hold SET loop_id = 'x'",
        "UPDATE reading SET judgement = 'normal'",
    ):
        with pytest.raises(Exception, match="cannot"):
            store.connection.execute(sql)
    store.connection.rollback()
    assert [h.hold_id for h in store.unpublished()] == [held]


def test_contact_numbers_rise_across_restarts(path: Path, store: Store) -> None:
    assert [store.next_contact(), store.next_contact()] == [1, 2]
    store.close()
    with Store.open(path, KEY) as reopened:
        assert reopened.next_contact() == 3


def test_nothing_readable_reaches_the_disk(path: Path, store: Store) -> None:
    store.record(LOOP, "marker_kind", "61", "ppm", NOW)
    files = [f for f in path.parent.iterdir() if f.name.startswith(path.name)]
    assert files
    for file in files:
        content = file.read_bytes()
        assert b"marker_kind" not in content and b"SQLite format 3" not in content
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(path).execute("SELECT * FROM reading")


def test_open_never_starts_afresh(path: Path, tmp_path: Path) -> None:
    with pytest.raises(StoreUnavailable):
        Store.open(path, KEY)
    assert not path.exists()
    with Store.create(path, KEY, DEVICE):
        pass
    with pytest.raises(StoreUnavailable):
        Store.create(path, KEY, DEVICE)
    for wrong in (OTHER_KEY, b"short", b""):
        with pytest.raises(StoreUnavailable):
            Store.open(path, wrong)
    plain = tmp_path / "plain.db"
    with sqlite3.connect(plain) as conn:
        conn.execute("CREATE TABLE reading (id text)")
    conn.close()
    with pytest.raises(StoreUnavailable):
        Store.open(plain, KEY)
    empty = tmp_path / "empty.db"
    empty.touch()
    with pytest.raises(StoreUnavailable):
        Store.open(empty, KEY)
    with Store.open(path, KEY) as store:
        store.connection.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreUnavailable, match="version"):
        Store.open(path, KEY)


def test_a_missing_driver_is_never_replaced_by_plain_sqlite(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "sqlcipher3", None)
    with pytest.raises(StoreUnavailable):
        Store.create(path, KEY, DEVICE)
    assert not path.exists()


@pytest.mark.parametrize("value", ["-1", "NaN", "Infinity", "1e3", "", "1.1234567"])
def test_a_value_that_is_not_a_plain_number_is_refused(
    store: Store, value: str
) -> None:
    with pytest.raises(ValueError):
        store.record(LOOP, "tds", value, "ppm", NOW)
    with pytest.raises(ValueError):
        store.record(LOOP, "tds", "1", "ppm", NOW.replace(tzinfo=None))


WRITER = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID
from devices.hold.store import Store
store = Store.open(Path(sys.argv[1]), bytes([7]) * 32)
while True:
    saved = store.record(UUID(int=60), "tds", "61", "ppm", datetime(2026, 3, 30, 12, tzinfo=UTC))
    print(saved.reading_id, flush=True)
"""


def test_every_confirmed_hold_survives_a_killed_process(
    path: Path, store: Store
) -> None:
    store.close()
    kept = 0
    for wanted in (1, 7, 20):
        process = subprocess.Popen(
            [sys.executable, "-c", WRITER, str(path)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert process.stdout
        confirmed = [process.stdout.readline().strip() for _ in range(wanted)]
        process.kill()
        confirmed += [
            line.strip() for line in process.stdout if len(line.strip()) == 36
        ]
        process.wait()
        process.stdout.close()
        with Store.open(path, KEY) as reopened:
            found = {str(h.hold_id) for h in reopened.unpublished()}
            assert set(confirmed) <= found
            # The reading and its hold were saved together or not at all.
            assert reopened.connection.execute(
                "SELECT count(*) FROM reading"
            ).fetchone() == (len(found),)
            assert not may_start(reopened, answer())
            assert len(found) >= kept + wanted
            kept = len(found)
