"""Roster commits, guarded starts and actual session outcomes.

Every command writes its session change, observation, receipt, audit and outbox
entry in one transaction. A repeated command returns its original receipt and
writes nothing else. Ending a session never depends on a loop release, a scan or
billing data.
"""

import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Connection, text

from app.centre.guard.service import Start, StartDenied, StationOut, start_within
from app.events.service import (
    Command,
    CommandConflict,
    JsonValue,
    Receipt,
    submit,
)
from app.finance.contracts.pricing import ServiceDisposition
from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.patients.keys import PatientKeys
from app.roster.preview import COLUMNS, Booking, ImportContext, classify, parse_csv
from app.sessions.contracts import (
    CommandReceipt,
    CommitResult,
    Disposition,
    FinishRequest,
    ImportBatch,
    OpenedSupply,
    RosterPage,
    SessionResult,
    SessionView,
    StartRequest,
    UndeliveredRequest,
)
from app.sessions.lifecycle import Refused, State, require_time, require_transition

SOURCE = "register"
MAX_PAGE = 200


class StockPort(Protocol):
    """Runs in the command's transaction. It must not commit or call out."""

    def ownership(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> ServiceDisposition | None: ...

    def used_at(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> datetime | None: ...

    def waste(
        self,
        conn: Connection,
        scope: Scope,
        session_id: UUID,
        event_id: UUID,
        opened: tuple[OpenedSupply, ...],
    ) -> None: ...


class UnscannedStock:
    """No accepted use exists yet. Opened supplies must still name real lots."""

    def ownership(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> ServiceDisposition | None:
        return None

    def used_at(
        self, conn: Connection, scope: Scope, session_id: UUID
    ) -> datetime | None:
        return None

    def waste(
        self,
        conn: Connection,
        scope: Scope,
        session_id: UUID,
        event_id: UUID,
        opened: tuple[OpenedSupply, ...],
    ) -> None:
        if not opened:
            return
        known = {
            (row.id, row.item_id): row.labelled
            for row in conn.execute(
                text("""SELECT l.id, l.item_id, EXISTS (
                        SELECT FROM public.serial_unit s
                        WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                              = (l.operator_id, l.site_id, l.entity_key, l.id)
                    ) AS labelled
                    FROM public.stock_lot l WHERE l.id = ANY(:lots)"""),
                {"lots": [line.lot_id for line in opened]},
            )
        }
        if any((line.lot_id, line.item_id) not in known for line in opened):
            raise Refused(422, "unknown_lot", ("opened",))
        # Without a serial, the wasted unit would stay available for a patient.
        if any(known[line.lot_id, line.item_id] for line in opened):
            raise Refused(422, "serial_required", ("opened",))


@dataclass(frozen=True)
class Committed:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: CommitResult
    created: bool


@dataclass(frozen=True)
class Changed:
    result: SessionResult
    created: bool


def _params(scope: Scope) -> dict[str, UUID | None]:
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
    )


def run_command(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    event_type: str,
    occurred_at: datetime,
    payload: dict[str, JsonValue],
    write: Callable[[Connection], None],
) -> tuple[Receipt, bool]:
    created = False

    def apply(conn: Connection, event_id: UUID) -> None:
        nonlocal created
        write(conn)
        created = True

    command = Command(
        command_key=key,
        event_id=key,
        correlation_id=key,
        device_id=None,
        sequence=None,
        event_type=event_type,
        occurred_at=occurred_at,
        payload=payload,
        destination="sessions",
    )
    try:
        receipt = submit(access, subject, binding, command, apply)
    except CommandConflict as exc:
        raise Refused(409, "command_conflict") from exc
    except StationOut as exc:
        raise Refused(409, "station_out_of_service") from exc
    except StartDenied as exc:
        raise Refused(
            409,
            "release_" + exc.readiness,
            retry="after_refresh" if exc.readiness == "stale" else "never",
        ) from exc
    return receipt, created


_FIND_BATCH = text("""
    SELECT b.id FROM public.import_batch b
    WHERE b.source = :source AND b.checksum = :checksum AND b.schema_version = 1
      AND (SELECT count(*) FROM public.import_row r
           WHERE r.operator_id = b.operator_id AND r.batch_id = b.id) = :rows
    ORDER BY b.received_at, b.id LIMIT 1
""")
_ADD_BATCH = text("""
    INSERT INTO public.import_batch
        (operator_id, id, site_id, entity_id, actor_id, source, source_date,
         schema_version, checksum)
    VALUES (:operator, :batch, :site, :entity, :actor, :source, :source_date, 1, :checksum)
""")
_ADD_ROW = text("""
    INSERT INTO public.import_row (operator_id, batch_id, line, payload)
    VALUES (:operator, :batch, :line, CAST(:payload AS jsonb))
""")
_ADD_BOOKING = text("""
    INSERT INTO public.external_booking
        (operator_id, site_id, entity_id, source, source_booking_id, fingerprint)
    VALUES (:operator, :site, :entity, :source, :booking, :fingerprint)
""")
_ADD_DRAFT = text("""
    WITH draft AS (
        INSERT INTO public.care_session
            (operator_id, site_id, entity_id, booking_id, patient_ref, batch_id, line, actor_id)
        VALUES (:operator, :site, :entity, :booking, :patient, :batch, :line, :actor)
        RETURNING id
    )
    INSERT INTO public.session_event
        (operator_id, site_id, entity_id, session_id, ordinal, kind, event_id, observed_at, actor_id)
    SELECT :operator, :site, CAST(:entity AS uuid), id, 1, 'drafted', :event, :occurred, :actor
    FROM draft
""")


def lock_roster(conn: Connection, scope: Scope) -> None:
    """Rosters and walk-ins of one place take turns."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": f"roster:{scope.operator_id}:{scope.site_id}:{scope.entity_id}:{SOURCE}"
        },
    )


def add_batch(
    conn: Connection,
    scope: Scope,
    keys: PatientKeys,
    site_code: str,
    batch: UUID,
    source: str,
    source_date: date,
    checksum: str,
    rows: list[Booking],
) -> None:
    conn.execute(
        _ADD_BATCH,
        dict(
            **_params(scope),
            batch=batch,
            source=source,
            source_date=source_date,
            checksum=bytes.fromhex(checksum),
        ),
    )
    conn.execute(
        _ADD_ROW,
        [
            dict(
                operator=scope.operator_id,
                batch=batch,
                line=row.line,
                payload=json.dumps(
                    _row_payload(site_code, row)
                    | {
                        "patient_ref": keys.seal(
                            scope.operator_id, batch, row.line, row.patient_ref
                        )
                    }
                ),
            )
            for row in rows
        ],
    )


def add_bookings(
    conn: Connection, scope: Scope, keys: PatientKeys, source: str, rows: list[Booking]
) -> None:
    conn.execute(
        _ADD_BOOKING,
        [
            dict(
                **_params(scope),
                source=source,
                booking=row.key.source_booking_id,
                fingerprint=keys.mark(scope.operator_id, row.fingerprint),
            )
            for row in rows
        ],
    )


def add_draft(
    conn: Connection,
    scope: Scope,
    *,
    booking: UUID,
    patient: UUID,
    batch: UUID,
    line: int,
    event: UUID,
    occurred: datetime,
) -> None:
    conn.execute(
        _ADD_DRAFT,
        dict(
            **_params(scope),
            booking=booking,
            patient=patient,
            batch=batch,
            line=line,
            event=event,
            occurred=occurred,
        ),
    )


def commit_roster(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    content: bytes,
    checksum: str,
    source_date: date,
    occurred_at: datetime,
) -> Committed:
    """Accept a whole file once and give each distinct booking one draft session."""
    site_code = access.read(subject, binding, "roster.commit")
    scope = binding.scope
    context = ImportContext(
        scope.operator_id, scope.site_id, scope.entity_id, site_code, SOURCE
    )
    actual, expected, rows, errors = parse_csv(context, content, checksum)
    if errors:
        raise _rejected(errors)
    distinct: dict[str, Booking] = {}
    for row in rows:
        distinct.setdefault(row.key.source_booking_id, row)
    keys = access.patients
    mark = partial(keys.mark, scope.operator_id)

    def write(conn: Connection) -> None:
        lock_roster(conn, scope)
        check_patient_keys(conn, access)
        fingerprints = {
            row.source_booking_id: row.fingerprint
            for row in conn.execute(
                text("""SELECT source_booking_id, fingerprint
                    FROM public.external_booking
                    WHERE source = :source AND source_booking_id = ANY(:ids)"""),
                {"source": SOURCE, "ids": list(distinct)},
            )
        }
        checked = classify(context, actual, expected, rows, [], fingerprints, mark)
        if checked.rejected:
            raise _rejected(checked.rejected)
        found = conn.scalar(
            _FIND_BATCH,
            {"source": SOURCE, "checksum": bytes.fromhex(actual), "rows": expected},
        )
        batch = key if found is None else found
        if found is None:
            add_batch(
                conn, scope, keys, site_code, batch, SOURCE, source_date, actual, rows
            )
        if checked.accepted:
            add_bookings(conn, scope, keys, SOURCE, list(checked.accepted))
        patients = {
            name: keys.patient_id(scope.operator_id, row.patient_ref)
            for name, row in distinct.items()
        }
        # A booking of a patient who already came as a walk-in waits for the manager.
        waiting = set(
            conn.scalars(
                text("""SELECT public.match_walk_ins(
                    CAST(:names AS text[]), CAST(:patients AS uuid[]),
                    CAST(:days AS text[]), :event)"""),
                {
                    "names": list(distinct),
                    "patients": [patients[name] for name in distinct],
                    "days": [r.service_date.isoformat() for r in distinct.values()],
                    "event": key,
                },
            )
        )
        missing = conn.execute(
            text("""SELECT b.booking_id, b.source_booking_id
                FROM public.external_booking b
                WHERE b.source = :source AND b.source_booking_id = ANY(:ids)
                  AND NOT EXISTS (SELECT FROM public.care_session s
                      WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                            = (b.operator_id, b.site_id, b.entity_key, b.booking_id))"""),
            {"source": SOURCE, "ids": list(distinct)},
        ).all()
        for row in missing:
            if row.source_booking_id not in waiting:
                add_draft(
                    conn,
                    scope,
                    booking=row.booking_id,
                    patient=patients[row.source_booking_id],
                    batch=batch,
                    line=distinct[row.source_booking_id].line,
                    event=key,
                    occurred=occurred_at,
                )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "roster.committed",
        occurred_at,
        {
            "source": SOURCE,
            "source_date": source_date.isoformat(),
            "checksum": actual,
            "rows": expected,
        },
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        found = conn.execute(
            text("""SELECT id, source, source_date, received_at
                FROM public.import_batch WHERE id = :batch"""),
            {
                "batch": conn.scalar(
                    _FIND_BATCH,
                    {
                        "source": SOURCE,
                        "checksum": bytes.fromhex(actual),
                        "rows": expected,
                    },
                )
            },
        ).one()
        waiting: int = conn.execute(
            text("""SELECT count(*) FROM public.external_booking b
                WHERE b.source = :source AND b.source_booking_id = ANY(:names)
                  AND NOT EXISTS (SELECT FROM public.care_session s
                      WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                            = (b.operator_id, b.site_id, b.entity_key, b.booking_id))
                  AND b.source_booking_id NOT IN (SELECT w.source_booking_id
                      FROM public.walk_in_sessions(CAST(:names AS text[])) w)"""),
            {"source": SOURCE, "names": list(distinct)},
        ).scalar_one()
    batch = ImportBatch(
        id=found.id,
        source=found.source,
        source_date=found.source_date,
        received_at=found.received_at,
        checksum=actual,
    )
    return Committed(
        CommitResult(
            receipt=to_receipt(receipt),
            batch=batch,
            bookings=len(distinct),
            waiting=waiting,
        ),
        created,
    )


def check_patient_keys(conn: Connection, access: Access) -> None:
    """Other keys would split one patient in two, or store a reference in the open."""
    last = conn.execute(
        text("""SELECT s.operator_id, s.patient_ref AS patient_id, s.batch_id, s.line,
                r.payload->>'patient_ref' AS stored
            FROM public.import_batch b
            JOIN public.care_session s
              ON (s.operator_id, s.batch_id) = (b.operator_id, b.id)
            JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
                 = (s.operator_id, s.batch_id, s.line)
            WHERE r.payload->>'patient_ref' IS NOT NULL
            ORDER BY b.received_at DESC, s.id LIMIT 1""")
    ).one_or_none()
    if last is None:
        return
    keys = access.patients
    reference = keys.open(last.operator_id, last.batch_id, last.line, last.stored)
    if (
        last.operator_id in keys.operators
        and keys.patient_id(last.operator_id, reference) != last.patient_id
    ):
        raise Refused(409, "patient_key_changed")


def _rejected(errors: Any) -> Refused:
    # Line and column only. The rejected values may identify a patient.
    fields = tuple(
        f"line_{error.line}" + (f".{error.field}" if error.field else "")
        for error in errors
    )
    return Refused(422, "roster_rejected", fields[:100])


def _row_payload(site_code: str, row: Booking) -> dict[str, str]:
    values = (
        row.key.source_booking_id,
        site_code,
        row.service_date.isoformat(),
        row.shift_code,
        row.patient_ref,
        row.booked_service,
        row.payer_code,
    )
    return dict(zip(COLUMNS, values, strict=True))


def to_receipt(receipt: Receipt) -> CommandReceipt:
    return CommandReceipt(event_id=receipt.event_id, accepted_at=receipt.accepted_at)


_LOCK_SESSION = text("""
    SELECT id, state, version FROM public.care_session
    WHERE id = :session FOR UPDATE
""")
_FACTS = text("""
    SELECT clock_timestamp() AS now, coalesce(max(ordinal), 0) AS ordinal,
           max(observed_at) FILTER (WHERE kind = 'started') AS started_at
    FROM public.session_event WHERE session_id = :session
""")
_ADVANCE = text("""
    UPDATE public.care_session
    SET state = :state, version = version + 1,
        station_id = coalesce(CAST(:station AS uuid), station_id),
        loop_version = coalesce(CAST(:loop_version AS bigint), loop_version)
    WHERE id = :session AND version = :version
""")
_ADD_EVENT = text("""
    INSERT INTO public.session_event
        (operator_id, site_id, entity_id, session_id, ordinal, kind, event_id,
         observed_at, reason, actor_id)
    VALUES (:operator, :site, :entity, :session, :ordinal, :state, :event,
            :observed, :reason, :actor)
""")
_ADD_DISPOSITION = text("""
    INSERT INTO public.service_disposition
        (operator_id, site_id, entity_id, session_id, revision, ownership, rate_revision,
         status, review_reasons, actor_id)
    SELECT :operator, :site, CAST(:entity AS uuid), CAST(:session AS uuid),
           coalesce(max(revision), 0) + 1, CAST(:ownership AS text),
           CAST(:rate AS uuid), CAST(:status AS text),
           CAST(:reasons AS text[]), CAST(:actor AS uuid)
    FROM public.service_disposition WHERE session_id = :session
""")


def advance(
    conn: Connection,
    scope: Scope,
    session_id: UUID,
    expected_version: int,
    event_id: UUID,
    target: State,
    occurred_at: datetime,
    reason: str | None = None,
    station: Start | None = None,
    observed_at: datetime | None = None,
) -> None:
    """`observed_at` is for a start that was over before anybody could record it."""
    row = conn.execute(_LOCK_SESSION, {"session": session_id}).one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    require_transition(State(row.state), target, row.version, expected_version)
    # Read after the lock, so a session started while this waited is included.
    facts = conn.execute(_FACTS, {"session": session_id}).one()
    require_time(occurred_at, facts.now, facts.started_at)
    params = dict(
        **_params(scope),
        session=session_id,
        state=target.value,
        version=expected_version,
        station=station.station_id if station else None,
        loop_version=station.version if station else None,
        ordinal=facts.ordinal + 1,
        event=event_id,
        # The guard checked the release at this instant, not at the caller's.
        observed=observed_at or (facts.now if target is State.STARTED else occurred_at),
        reason=reason,
    )
    if conn.execute(_ADVANCE, params).rowcount != 1:
        raise Refused(409, "stale_version", retry="after_refresh")
    conn.execute(_ADD_EVENT, params)


def add_disposition(
    conn: Connection,
    scope: Scope,
    session_id: UUID,
    ownership: ServiceDisposition | None,
    rate_revision: UUID | None = None,
) -> None:
    """Append the next revision. The caller holds the session lock."""
    reasons = [] if rate_revision else ["missing_rate"]
    if ownership is None:
        reasons.insert(0, "missing_scan")
    conn.execute(
        _ADD_DISPOSITION,
        dict(
            **_params(scope),
            session=session_id,
            ownership=ownership.value if ownership else None,
            rate=rate_revision,
            status="review" if reasons else "confirmed",
            reasons=reasons,
        ),
    )


def start_session(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    version: int,
    request: StartRequest,
) -> Changed:
    access.read(subject, binding, "session.start")
    station = Start(request.station_id, request.loop_id, request.loop_version)

    def write(conn: Connection) -> None:
        start_within(
            conn,
            binding.scope,
            station,
            lambda current: advance(
                current,
                binding.scope,
                session_id,
                version,
                key,
                State.STARTED,
                request.occurred_at,
                station=station,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "session.started",
        request.occurred_at,
        {
            "session_id": str(session_id),
            "version": version,
            "station_id": str(request.station_id),
            "loop_id": str(request.loop_id),
            "loop_version": request.loop_version,
            "patient_confirmed": True,
        },
        write,
    )
    return _changed(access, binding, receipt, session_id, created)


def finish_session(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    version: int,
    request: FinishRequest,
    stock: StockPort,
) -> Changed:
    """End an existing session. No release, missing scan or price prevents it."""
    access.read(subject, binding, "session.terminate")
    target = State(request.outcome)

    def write(conn: Connection) -> None:
        advance(
            conn,
            binding.scope,
            session_id,
            version,
            key,
            target,
            request.occurred_at,
            request.reason,
        )
        # A scan refuses a time after the end. Refuse the same pair here, so the
        # order of the two requests does not matter. A valid end always exists,
        # because the scan's own time is accepted.
        used_at = stock.used_at(conn, binding.scope, session_id)
        if used_at is not None and request.occurred_at < used_at:
            raise Refused(422, "before_recorded_use", ("occurred_at",))
        add_disposition(
            conn,
            binding.scope,
            session_id,
            stock.ownership(conn, binding.scope, session_id),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "session." + target.value,
        request.occurred_at,
        {
            "session_id": str(session_id),
            "version": version,
            "reason": request.reason,
            "disposition_revision": 1,
        },
        write,
    )
    return _changed(access, binding, receipt, session_id, created)


def record_undelivered(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    booking_id: UUID,
    version: int,
    request: UndeliveredRequest,
    stock: StockPort,
) -> Changed:
    """Close a draft without care. Opened supplies are waste, never a use."""
    access.read(subject, binding, "session.close_undelivered")
    with scoped_transaction(access.engine, binding.scope) as conn:
        session_id = conn.scalar(
            text("SELECT id FROM public.care_session WHERE booking_id = :booking"),
            {"booking": booking_id},
        )
    if not isinstance(session_id, UUID):
        raise Refused(404, "not_found")
    target = State(request.outcome)

    def write(conn: Connection) -> None:
        advance(
            conn,
            binding.scope,
            session_id,
            version,
            key,
            target,
            request.occurred_at,
            request.reason,
        )
        stock.waste(conn, binding.scope, session_id, key, request.opened)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "session." + target.value,
        request.occurred_at,
        {
            "session_id": str(session_id),
            "version": version,
            "reason": request.reason,
            "opened": [
                line.model_dump(mode="json", exclude_none=True)
                for line in request.opened
            ],
        },
        write,
    )
    return _changed(access, binding, receipt, session_id, created)


_VIEW = """
    SELECT s.id AS session_id, s.booking_id, s.patient_ref AS patient_id, s.state,
           s.operator_id, s.batch_id, s.line,
           s.version, s.station_id, s.loop_version, r.payload AS booking,
           b.observed_at AS started_at, e.observed_at AS ended_at, e.reason,
           coalesce(o.payload->'opened', '[]'::jsonb) AS opened,
           d.revision, d.status, d.ownership, d.rate_revision, d.review_reasons
    FROM public.care_session s
    JOIN public.import_row r
      ON (r.operator_id, r.batch_id, r.line) = (s.operator_id, s.batch_id, s.line)
    LEFT JOIN public.session_event b
      ON (b.operator_id, b.site_id, b.entity_key, b.session_id)
         = (s.operator_id, s.site_id, s.entity_key, s.id) AND b.kind = 'started'
    LEFT JOIN public.session_event e
      ON (e.operator_id, e.site_id, e.entity_key, e.session_id)
         = (s.operator_id, s.site_id, s.entity_key, s.id)
         AND e.kind IN ('completed', 'shortened', 'cancelled', 'missed')
    LEFT JOIN public.observation o
      ON (o.operator_id, o.event_id) = (e.operator_id, e.event_id)
    LEFT JOIN LATERAL (
        SELECT * FROM public.service_disposition d
        WHERE (d.operator_id, d.site_id, d.entity_key, d.session_id)
              = (s.operator_id, s.site_id, s.entity_key, s.id)
        ORDER BY d.revision DESC LIMIT 1
    ) d ON true
"""


def _view(row: Any, keys: PatientKeys) -> SessionView:
    booking = row.booking
    return SessionView(
        session_id=row.session_id,
        booking_id=row.booking_id,
        source_booking_id=booking["source_booking_id"],
        service_date=date.fromisoformat(booking["service_date"]),
        shift_code=booking["shift_code"],
        patient_ref=keys.open(
            row.operator_id, row.batch_id, row.line, booking["patient_ref"]
        ),
        patient_id=row.patient_id,
        booked_service=booking["booked_service"],
        payer_code=booking["payer_code"],
        state=row.state,
        version=row.version,
        station_id=row.station_id,
        loop_version=row.loop_version,
        started_at=row.started_at,
        ended_at=row.ended_at,
        reason=row.reason,
        opened=row.opened,
        disposition=None
        if row.revision is None
        else Disposition(
            revision=row.revision,
            status=row.status,
            ownership=row.ownership,
            rate_revision=row.rate_revision,
            review_reasons=row.review_reasons,
        ),
    )


def load_session(conn: Connection, session_id: UUID, keys: PatientKeys) -> SessionView:
    row = conn.execute(
        text(_VIEW + " WHERE s.id = :session"), {"session": session_id}
    ).one_or_none()
    if row is None:
        raise Refused(404, "not_found")
    return _view(row, keys)


def _changed(
    access: Access, binding: Binding, receipt: Receipt, session_id: UUID, created: bool
) -> Changed:
    with scoped_transaction(access.engine, binding.scope) as conn:
        session = load_session(conn, session_id, access.patients)
    return Changed(SessionResult(receipt=to_receipt(receipt), session=session), created)


def read_session(
    access: Access, subject: str, binding: Binding, session_id: UUID
) -> SessionView:
    access.read(subject, binding, "session.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return load_session(conn, session_id, access.patients)


def _encode_cursor(shift_code: str, session_id: UUID) -> str:
    raw = json.dumps([shift_code, str(session_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        shift_code, session_id = json.loads(
            base64.b64decode(cursor, altchars=b"-_", validate=True)
        )
        if not isinstance(shift_code, str):
            raise ValueError
        return shift_code, UUID(session_id)
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise Refused(422, "invalid_cursor", ("cursor",)) from exc


def centre_day(access: Access, subject: str, binding: Binding) -> date:
    """A device may be set to another time zone, or to a wrong one."""
    access.read(subject, binding, "station.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        today: date = conn.execute(
            text("""SELECT timezone(s.timezone, clock_timestamp())::date
                    FROM public.site s""")
        ).scalar_one()
    return today


def read_roster(
    access: Access,
    subject: str,
    binding: Binding,
    service_date: date,
    shift_code: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> RosterPage:
    access.read(subject, binding, "roster.read")
    if not 0 < limit <= MAX_PAGE:
        raise Refused(422, "invalid_limit", ("limit",))
    where = " WHERE r.payload->>'service_date' = :day"
    params: dict[str, object] = {"day": service_date.isoformat(), "limit": limit + 1}
    if shift_code is not None:
        where += " AND r.payload->>'shift_code' = :shift"
        params["shift"] = shift_code
    page = where
    if cursor is not None:
        after_shift, after_session = _decode_cursor(cursor)
        page += (
            " AND (r.payload->>'shift_code' COLLATE \"C\", s.id)"
            " > (CAST(:after_shift AS text), CAST(:after_session AS uuid))"
        )
        params.update(after_shift=after_shift, after_session=after_session)
    with scoped_transaction(access.engine, binding.scope) as conn:
        # One statement, so the counts and the page show the same moment. An
        # empty page still returns one row, which holds the counts alone.
        found = conn.execute(
            text(f"""
                WITH total AS (
                    SELECT s.state, count(*) AS sessions FROM public.care_session s
                    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
                         = (s.operator_id, s.batch_id, s.line)
                    {where} GROUP BY s.state
                ), page AS (
                    {_VIEW} {page}
                    ORDER BY r.payload->>'shift_code' COLLATE "C", s.id LIMIT :limit
                )
                SELECT (SELECT coalesce(json_object_agg(state, sessions), '{{}}')
                        FROM total) AS totals, page.*
                FROM (SELECT) AS one LEFT JOIN page ON true
                ORDER BY page.booking->>'shift_code' COLLATE "C", page.session_id"""),
            params,
        ).all()
    rows = [row for row in found if row.session_id is not None]
    totals = found[0].totals
    views = tuple(_view(row, access.patients) for row in rows[:limit])
    return RosterPage(
        service_date=service_date,
        counts={state: totals.get(state.value, 0) for state in State},
        sessions=views,
        next_cursor=_encode_cursor(views[-1].shift_code, views[-1].session_id)
        if len(rows) > limit
        else None,
    )
