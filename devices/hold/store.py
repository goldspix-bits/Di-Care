"""Encrypted record of readings, holds and unsent events on one device.

A reading over its limit latches a hold on its loop, in the same transaction.
Nothing on the device can clear that hold. Only a release that the server names
does. Every doubt, such as a missing policy or answer, means no start.

An event keeps its number and identifier until the server has given a final
answer, however often it is sent.
"""

import importlib
import json
import re
import secrets
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import TracebackType
from typing import Any, Literal
from uuid import UUID, uuid4

SCHEMA_VERSION = 3
MOST_EVENTS = 50  # As the server allows in one batch.
LONGEST_WAIT = 300
Judgement = Literal["normal", "over", "unjudged"]

_SCHEMA = """
    CREATE TABLE device (
        one integer PRIMARY KEY CHECK (one = 1),
        id text NOT NULL,
        contact integer NOT NULL DEFAULT 0
    );
    CREATE TABLE policy (
        kind text PRIMARY KEY,
        version text NOT NULL,
        unit text NOT NULL,
        maximum text NOT NULL,
        valid_until text NOT NULL
    );
    CREATE TABLE reading (
        sequence integer PRIMARY KEY AUTOINCREMENT,
        id text NOT NULL UNIQUE,
        loop_id text NOT NULL,
        kind text NOT NULL,
        value text NOT NULL,
        unit text NOT NULL,
        observed_at text NOT NULL,
        judgement text NOT NULL CHECK (judgement IN ('normal', 'over', 'unjudged')),
        -- What it was judged against, whatever the policy says later.
        policy_version text,
        maximum text,
        CHECK ((judgement = 'unjudged') = (policy_version IS NULL)),
        CHECK ((policy_version IS NULL) = (maximum IS NULL))
    );
    CREATE TABLE hold (
        reading_id text PRIMARY KEY REFERENCES reading (id),
        loop_id text NOT NULL,
        accepted_at text,
        released_at text
    );
    CREATE TRIGGER reading_kept BEFORE DELETE ON reading
        BEGIN SELECT RAISE(ABORT, 'A reading cannot be removed'); END;
    CREATE TRIGGER reading_fixed BEFORE UPDATE ON reading
        BEGIN SELECT RAISE(ABORT, 'A reading cannot change'); END;
    CREATE TRIGGER hold_kept BEFORE DELETE ON hold
        BEGIN SELECT RAISE(ABORT, 'A hold cannot be removed'); END;
    CREATE TRIGGER hold_new BEFORE INSERT ON hold
        WHEN NEW.accepted_at IS NOT NULL OR NEW.released_at IS NOT NULL
        BEGIN SELECT RAISE(ABORT, 'A hold cannot begin released'); END;
    CREATE TRIGGER hold_steps BEFORE UPDATE ON hold
        WHEN NEW.reading_id IS NOT OLD.reading_id OR NEW.loop_id IS NOT OLD.loop_id
            OR (OLD.accepted_at IS NOT NULL AND NEW.accepted_at IS NOT OLD.accepted_at)
            OR (OLD.released_at IS NOT NULL AND NEW.released_at IS NOT OLD.released_at)
            OR (NEW.released_at IS NOT NULL AND OLD.accepted_at IS NULL)
        BEGIN SELECT RAISE(ABORT, 'A hold cannot change this way'); END;
"""

# Added in version 2. Its numbers continue after those of the readings.
_OUTBOX = """
    CREATE TABLE outbox (
        sequence integer PRIMARY KEY AUTOINCREMENT,
        event_id text NOT NULL UNIQUE,
        recorded_by text NOT NULL,
        body text NOT NULL,
        status text NOT NULL DEFAULT 'pending' CHECK (status IN
            ('pending', 'accepted', 'contested', 'quarantined', 'conflict', 'rejected')),
        reason text,
        attempts integer NOT NULL DEFAULT 0,
        next_try text NOT NULL DEFAULT ''
    );
    INSERT INTO sqlite_sequence (name, seq)
        SELECT 'outbox', coalesce(max(sequence), 0) FROM reading;
    CREATE TRIGGER event_kept BEFORE DELETE ON outbox
        BEGIN SELECT RAISE(ABORT, 'An event cannot be removed'); END;
    CREATE TRIGGER event_fixed BEFORE UPDATE ON outbox
        WHEN OLD.status <> 'pending' OR NEW.sequence IS NOT OLD.sequence
            OR NEW.event_id IS NOT OLD.event_id OR NEW.body IS NOT OLD.body
            OR NEW.recorded_by IS NOT OLD.recorded_by
        BEGIN SELECT RAISE(ABORT, 'An event cannot change this way'); END;
"""

# Added in version 3. The proof shows the server that a report comes from this file.
_ORIGIN = """
    CREATE TABLE proof (
        one integer PRIMARY KEY CHECK (one = 1),
        secret text NOT NULL
    );
    CREATE TABLE centre (
        one integer PRIMARY KEY CHECK (one = 1),
        operator_id text NOT NULL,
        site_id text NOT NULL,
        entity_id text
    );
    CREATE TABLE recorder (
        reading_id text PRIMARY KEY REFERENCES reading (id),
        person text NOT NULL,
        -- Two people can be named for one reading. Neither may release the hold.
        also text
    );
    CREATE TRIGGER centre_kept BEFORE DELETE ON centre
        BEGIN SELECT RAISE(ABORT, 'A centre cannot be removed'); END;
    CREATE TRIGGER centre_fixed BEFORE UPDATE ON centre
        BEGIN SELECT RAISE(ABORT, 'A centre cannot change'); END;
    CREATE TRIGGER recorder_kept BEFORE DELETE ON recorder
        BEGIN SELECT RAISE(ABORT, 'A recorder cannot be removed'); END;
    CREATE TRIGGER recorder_fixed BEFORE UPDATE ON recorder
        BEGIN SELECT RAISE(ABORT, 'A recorder cannot change'); END;
"""


def _new_proof() -> str:
    return f"INSERT INTO proof (one, secret) VALUES (1, '{secrets.token_hex(32)}');"


_VALUE = re.compile(r"[0-9]{1,14}(\.[0-9]{1,6})?")
# The latest reading of a kind on a loop could not be judged.
_UNJUDGED = """
    SELECT count(*) FROM reading r
    WHERE r.judgement = 'unjudged' AND r.loop_id = :loop
      AND NOT EXISTS (SELECT 1 FROM reading later
                      WHERE later.loop_id = r.loop_id AND later.kind = r.kind
                        AND later.sequence > r.sequence)
"""


class StoreUnavailable(Exception):
    """The encrypted file cannot be used. Treat every loop as unknown."""


@dataclass(frozen=True)
class Centre:
    """Where this device belongs. The same loop identifier can exist elsewhere."""

    operator_id: UUID
    site_id: UUID
    entity_id: UUID | None


@dataclass(frozen=True)
class Policy:
    version: str
    kind: str
    unit: str
    maximum: str
    valid_until: datetime


@dataclass(frozen=True)
class Recorded:
    reading_id: UUID
    judgement: Judgement


@dataclass(frozen=True)
class Hold:
    hold_id: UUID
    loop_id: UUID
    observed_at: datetime
    policy_version: str
    kind: str
    value: str
    unit: str
    maximum: str
    recorded_by: UUID | None = None
    also_recorded_by: UUID | None = None


@dataclass(frozen=True)
class Meter:
    """Which meter was read, and who read it, so that the reading can be sent."""

    meter_id: UUID
    recorded_by: UUID


@dataclass(frozen=True)
class Event:
    sequence: int
    event_id: UUID
    body: dict[str, Any]


@dataclass(frozen=True)
class Problem:
    """An event with a final answer that a person has to look at."""

    sequence: int
    event_id: UUID
    status: str
    reason: str | None


@dataclass(frozen=True)
class Answer:
    """What the server just said about one loop. Keep it in memory only.

    `received` comes from this device's monotonic clock, taken before asking.
    """

    loop_id: UUID
    readiness: str
    good_for: float
    received: float


def _number(value: str) -> Decimal:
    if not _VALUE.fullmatch(value):
        raise ValueError("Use a plain number with up to six decimals")
    return Decimal(value)


def _instant(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("A time needs a time zone")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _connect(path: Path, key: bytes) -> Any:
    """Open an existing file with SQLCipher, or fail. Plain SQLite is no fallback."""
    if len(key) != 32:
        raise StoreUnavailable("The key must have 32 bytes")
    connection = None
    try:
        driver = importlib.import_module("sqlcipher3").dbapi2
        connection = driver.connect(
            f"{path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None
        )
        connection.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        if not connection.execute("PRAGMA cipher_version").fetchone():
            raise StoreUnavailable("The driver does not encrypt")
        connection.execute("PRAGMA cipher_log_level = NONE")
        connection.execute("PRAGMA busy_timeout = 5000")
        # The first read fails unless the key fits this file.
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        connection.execute("PRAGMA journal_mode = WAL")
        # A confirmed write must survive a power cut, not only a crash.
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
    except Exception as exc:
        if connection is not None:
            connection.close()
        if isinstance(exc, StoreUnavailable):
            raise
        raise StoreUnavailable("The encrypted file cannot be opened") from exc


class Store:
    """One device's file. Keep its key elsewhere, never beside the file."""

    def __init__(self, connection: Any) -> None:
        self.connection = connection
        self.device_id = UUID(connection.execute("SELECT id FROM device").fetchone()[0])

    @classmethod
    def create(
        cls, path: Path, key: bytes, device_id: UUID, centre: Centre | None = None
    ) -> "Store":
        """Start a new device. Never call this because a file is missing."""
        try:
            importlib.import_module("sqlcipher3")
            path.touch(exist_ok=False)
        except (ImportError, OSError) as exc:
            raise StoreUnavailable("The encrypted file cannot be created") from exc
        try:
            connection = _connect(path, key)
        except StoreUnavailable:
            path.unlink()
            raise
        # One script, so that an interrupted setup is never a usable store.
        connection.executescript(
            f"BEGIN IMMEDIATE; {_SCHEMA} {_OUTBOX} {_ORIGIN} {_new_proof()}"
            f"INSERT INTO device (one, id) VALUES (1, '{device_id}');"
            f"PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
        )
        store = cls(connection)
        if centre is not None:
            store.bind(centre)
        return store

    @classmethod
    def open(cls, path: Path, key: bytes) -> "Store":
        """Open a device's file. A missing file means lost holds, not none."""
        if not path.is_file():
            raise StoreUnavailable("The encrypted file is missing")
        connection = _connect(path, key)
        (version,) = connection.execute("PRAGMA user_version").fetchone()
        if version in (1, 2):
            older = _OUTBOX if version == 1 else ""
            # All or nothing. The version is part of the same transaction.
            try:
                connection.executescript(
                    f"BEGIN IMMEDIATE; {older} {_ORIGIN} {_new_proof()}"
                    f"PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
                )
            except Exception as exc:
                connection.close()
                raise StoreUnavailable("The file could not be upgraded") from exc
            version = SCHEMA_VERSION
        if version != SCHEMA_VERSION:
            connection.close()
            raise StoreUnavailable(f"Unsupported file version {version}")
        return cls(connection)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    @contextmanager
    def _write(self) -> Iterator[None]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")

    @property
    def centre(self) -> Centre | None:
        row = self.connection.execute(
            "SELECT operator_id, site_id, entity_id FROM centre"
        ).fetchone()
        if row is None:
            return None
        operator, site, entity = row
        return Centre(UUID(operator), UUID(site), UUID(entity) if entity else None)

    def bind(self, centre: Centre) -> None:
        """Say where the device belongs. It sends no hold before, and never moves."""
        with self._write():
            entity = centre.entity_id
            self.connection.execute(
                "INSERT OR IGNORE INTO centre VALUES (1, ?, ?, ?)",
                (
                    str(centre.operator_id),
                    str(centre.site_id),
                    str(entity) if entity else None,
                ),
            )
            if self.centre != centre:
                raise ValueError("The device belongs to another centre")

    @property
    def proof(self) -> str:
        """Send this with every report. Never write it down or log it."""
        (secret,) = self.connection.execute("SELECT secret FROM proof").fetchone()
        return str(secret)

    @property
    def proof_hash(self) -> str:
        """What the site registers when it designates this device."""
        return sha256(self.proof.encode()).hexdigest()

    def set_policy(self, policy: Policy) -> None:
        """Replace the limit for one kind of reading. Earlier judgements stay."""
        _number(policy.maximum)
        with self._write():
            self.connection.execute(
                "INSERT OR REPLACE INTO policy VALUES (?, ?, ?, ?, ?)",
                (
                    policy.kind,
                    policy.version,
                    policy.unit,
                    policy.maximum,
                    _instant(policy.valid_until),
                ),
            )

    def record(
        self,
        loop_id: UUID,
        kind: str,
        value: str,
        unit: str,
        observed_at: datetime,
        meter: Meter | None = None,
        recorded_by: UUID | None = None,
    ) -> Recorded:
        """Save a reading and any hold it causes. Confirm only after this returns.

        With a meter, the reading is also queued. One over its limit is sent as
        its hold instead.
        """
        number, observed, reading = _number(value), _instant(observed_at), uuid4()
        with self._write():
            row = self.connection.execute(
                """SELECT version, maximum FROM policy
                   WHERE kind = ? AND unit = ? AND valid_until > ?""",
                (kind, unit, observed),
            ).fetchone()
            version, maximum = row or (None, None)
            judgement: Judgement = "unjudged"
            if maximum is not None:
                judgement = "over" if number > Decimal(maximum) else "normal"
            self.connection.execute(
                """INSERT INTO reading (id, loop_id, kind, value, unit, observed_at,
                       judgement, policy_version, maximum)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(reading), str(loop_id), kind, value, unit, observed, judgement,
                 version, maximum),
            )  # fmt: skip
            if judgement == "over":
                self.connection.execute(
                    "INSERT INTO hold (reading_id, loop_id) VALUES (?, ?)",
                    (str(reading), str(loop_id)),
                )
                named = (recorded_by, meter and meter.recorded_by)
                people = list(dict.fromkeys(str(one) for one in named if one))
                if people:
                    self.connection.execute(
                        "INSERT INTO recorder VALUES (?, ?, ?)",
                        (str(reading), people[0], people[1] if people[1:] else None),
                    )
            elif meter is not None:
                request = dict(
                    meter_id=str(meter.meter_id),
                    value=value,
                    unit=unit,
                    captured_at=observed,
                )
                self._add(meter.recorded_by, dict(kind="reading", request=request))
        return Recorded(reading, judgement)

    def _add(self, recorded_by: UUID, body: dict[str, Any]) -> Event:
        event_id = uuid4()
        added = self.connection.execute(
            "INSERT INTO outbox (event_id, recorded_by, body) VALUES (?, ?, ?)",
            (str(event_id), str(recorded_by), json.dumps(body)),
        )
        return Event(int(added.lastrowid), event_id, body)

    def queue(self, recorded_by: UUID, body: dict[str, Any]) -> Event:
        """Save an event to send. Confirm only after this returns."""
        with self._write():
            return self._add(recorded_by, body)

    def waiting(self, recorded_by: UUID, now: datetime) -> tuple[Event, ...]:
        """The next batch of one person's events, oldest first."""
        rows = self.connection.execute(
            """SELECT sequence, event_id, body FROM outbox
               WHERE status = 'pending' AND recorded_by = ? AND next_try <= ?
               ORDER BY sequence LIMIT ?""",
            (str(recorded_by), _instant(now), MOST_EVENTS),
        ).fetchall()
        return tuple(Event(n, UUID(event), json.loads(body)) for n, event, body in rows)

    def settle(self, event_id: UUID, status: str, reason: str | None) -> None:
        """Note the server's final answer. A later one changes nothing."""
        with self._write():
            self.connection.execute(
                """UPDATE outbox SET status = ?, reason = ?
                   WHERE event_id = ? AND status = 'pending'""",
                (status, reason, str(event_id)),
            )

    def postpone(self, events: Iterable[Event], now: datetime) -> None:
        """Wait longer after every attempt without a final answer."""
        with self._write():
            for event in events:
                row = self.connection.execute(
                    """SELECT attempts FROM outbox
                       WHERE event_id = ? AND status = 'pending'""",
                    (str(event.event_id),),
                ).fetchone()
                if row is None:
                    continue
                wait = min(2 ** min(row[0] + 1, 16), LONGEST_WAIT)
                self.connection.execute(
                    """UPDATE outbox SET attempts = attempts + 1, next_try = ?
                       WHERE event_id = ?""",
                    (_instant(now + timedelta(seconds=wait)), str(event.event_id)),
                )

    def problems(self) -> tuple[Problem, ...]:
        rows = self.connection.execute(
            """SELECT sequence, event_id, status, reason FROM outbox
               WHERE status NOT IN ('pending', 'accepted') ORDER BY sequence"""
        ).fetchall()
        return tuple(Problem(n, UUID(event), *rest) for n, event, *rest in rows)

    def may_start(
        self, loop_id: UUID, answer: Answer | None, *, now: datetime, clock: float
    ) -> bool:
        """Whether to offer a start. The server still decides when it is sent."""
        if (
            answer is None
            or answer.loop_id != loop_id
            or answer.readiness != "released"
            or not 0 <= clock - answer.received < answer.good_for
        ):
            return False
        loop = {"loop": str(loop_id), "now": _instant(now)}
        run = self.connection.execute
        (held,) = run(
            "SELECT count(*) FROM hold WHERE loop_id = :loop AND released_at IS NULL",
            loop,
        ).fetchone()
        (unjudged,) = run(_UNJUDGED, loop).fetchone()
        policies, current = run(
            "SELECT count(*), coalesce(sum(valid_until > :now), 0) FROM policy", loop
        ).fetchone()
        return bool(held == 0 and unjudged == 0 and 0 < policies == current)

    def name_recorder(self, hold_id: UUID, person: UUID) -> None:
        """Say who read the meter, for a hold that does not name anybody yet.

        Ask the people of that shift. A name cannot be changed afterwards.
        """
        with self._write():
            added = self.connection.execute(
                """INSERT INTO recorder SELECT reading_id, ?, NULL FROM hold
                   WHERE reading_id = ? AND accepted_at IS NULL
                     AND reading_id NOT IN (SELECT reading_id FROM recorder)""",
                (str(person), str(hold_id)),
            )
            if added.rowcount != 1:
                raise ValueError("No such hold waits for a name")

    def unpublished(self) -> tuple[Hold, ...]:
        """Holds that the server has not accepted yet, oldest first.

        One without `recorded_by` waits for `name_recorder`, and is not sent until then.
        """
        rows = self.connection.execute(
            """SELECT r.id, r.loop_id, r.observed_at, r.policy_version, r.kind, r.value,
                      r.unit, r.maximum, p.person, p.also
               FROM hold h JOIN reading r ON r.id = h.reading_id
               LEFT JOIN recorder p ON p.reading_id = r.id
               WHERE h.accepted_at IS NULL ORDER BY r.sequence"""
        ).fetchall()
        return tuple(
            Hold(
                UUID(hold),
                UUID(loop),
                datetime.fromisoformat(observed),
                policy,
                kind,
                value,
                unit,
                maximum,
                UUID(person) if person else None,
                UUID(also) if also else None,
            )
            for hold, loop, observed, policy, kind, value, unit, maximum, person, also in rows
        )

    def pending(self, loop_id: UUID) -> int:
        """What the server cannot know about a loop: unsent holds, unjudged readings."""
        # One question, so that both counts belong to the same moment.
        (waiting,) = self.connection.execute(
            f"""SELECT (SELECT count(*) FROM hold
                        WHERE loop_id = :loop AND accepted_at IS NULL)
                       + ({_UNJUDGED})""",
            {"loop": str(loop_id)},
        ).fetchone()
        return int(waiting)

    def accept(self, hold_id: UUID) -> None:
        """Note the server's receipt. The loop stays held."""
        with self._write():
            self.connection.execute(
                """UPDATE hold SET accepted_at = ?
                   WHERE reading_id = ? AND accepted_at IS NULL""",
                (_instant(datetime.now(UTC)), str(hold_id)),
            )

    def shown_holds(self, loop_id: UUID) -> tuple[UUID, ...]:
        """Accepted holds that still block this loop here."""
        rows = self.connection.execute(
            """SELECT reading_id FROM hold
               WHERE loop_id = ? AND accepted_at IS NOT NULL AND released_at IS NULL
               ORDER BY accepted_at, reading_id""",
            (str(loop_id),),
        ).fetchall()
        return tuple(UUID(hold) for (hold,) in rows)

    def apply_released(self, holds: Iterable[UUID]) -> None:
        """Clear holds that the server named as released, and no others."""
        with self._write():
            for hold in holds:
                row = self.connection.execute(
                    "SELECT accepted_at FROM hold WHERE reading_id = ?", (str(hold),)
                ).fetchone()
                if row is not None and row[0] is None:
                    raise ValueError("The server cannot release a hold it never got")
                self.connection.execute(
                    """UPDATE hold SET released_at = ?
                       WHERE reading_id = ? AND released_at IS NULL""",
                    (_instant(datetime.now(UTC)), str(hold)),
                )

    def next_contact(self) -> int:
        """A number that rises with every report, also after a restart."""
        with self._write():
            self.connection.execute("UPDATE device SET contact = contact + 1")
            (number,) = self.connection.execute("SELECT contact FROM device").fetchone()
        return int(number)
