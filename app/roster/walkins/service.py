"""Start the record of a patient without a booking, and join it to a late booking.

A walk-in is a roster of one line from its own source. So everything that works for a
booked session works for it too.
"""

import csv
import io
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.roster.preview import COLUMNS, ImportContext, parse_csv
from app.roster.walkins.contracts import (
    Match,
    MatchDecision,
    MatchResult,
    WalkIn,
    WalkInRequest,
    WalkInResult,
    WalkIns,
)
from app.sessions.lifecycle import Refused, require_time
from app.sessions.service import (
    add_batch,
    add_bookings,
    add_draft,
    check_patient_keys,
    lock_roster,
    run_command,
    to_receipt,
)

ACTION = "roster.walk_in"
SOURCE = "walk_in"
_TODAY = text("""
    SELECT timezone(s.timezone, clock_timestamp())::date AS today,
           clock_timestamp() AS now
    FROM public.site s
""")
_SESSION = """
    FROM public.care_session s
    JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
        = (s.operator_id, s.batch_id, s.line)
"""
_BOOKED = text(f"""
    SELECT EXISTS (SELECT {_SESSION}
        WHERE s.patient_ref = :patient AND r.payload->>'service_date' = :day
          AND s.state IN ('draft', 'started'))
    OR EXISTS (SELECT FROM public.booking_match m
        JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
            = (m.operator_id, m.site_id, m.entity_key, m.session_id)
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
            = (s.operator_id, s.batch_id, s.line)
        WHERE s.patient_ref = :patient AND r.payload->>'service_date' = :day
          AND NOT EXISTS (SELECT FROM public.match_decision d
              WHERE d.booking_id = m.booking_id))
""")
_ADD = text("""
    INSERT INTO public.walk_in
        (operator_id, site_id, entity_id, session_id, event_id, reason, actor_id)
    SELECT s.operator_id, s.site_id, s.entity_id, s.id, :event, :reason, :actor
    FROM public.care_session s WHERE s.batch_id = :event
""")
_DECIDE = text("""
    INSERT INTO public.match_decision
        (operator_id, site_id, entity_id, booking_id, event_id, verdict, reason, actor_id)
    VALUES (:operator, :site, :entity, :booking, :event, :verdict, :reason, :actor)
""")
# The line that announced the booking. A later file repeats it without changes.
_LINE = """
    SELECT r.batch_id, r.line, r.payload FROM public.import_row r
    JOIN public.import_batch n ON (n.operator_id, n.id) = (r.operator_id, r.batch_id)
    WHERE n.source = 'register' AND r.payload->>'source_booking_id' = {name}
    ORDER BY n.received_at, r.batch_id, r.line LIMIT 1
"""
_MATCH = text(f"""
    SELECT m.booking_id, s.patient_ref AS patient, x.batch_id, x.line
    FROM public.booking_match m
    JOIN public.external_booking b ON (b.operator_id, b.site_id, b.entity_key, b.booking_id)
        = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
    JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
        = (m.operator_id, m.site_id, m.entity_key, m.session_id)
    CROSS JOIN LATERAL ({_LINE.format(name="b.source_booking_id")}) x
    WHERE m.booking_id = :booking
""")
_WALK_INS = f"""
    SELECT s.id AS session_id, s.operator_id, s.batch_id, s.line, s.state, r.payload,
           w.reason, w.created_at AS recorded_at, w.actor_id AS recorded_by,
           (SELECT b.source_booking_id FROM public.booking_match m
            JOIN public.match_decision d ON d.booking_id = m.booking_id
                AND d.verdict = 'same'
            JOIN public.external_booking b ON b.booking_id = m.booking_id
            WHERE m.session_id = s.id) AS linked_booking
    {_SESSION}
    JOIN public.walk_in w ON (w.operator_id, w.site_id, w.entity_key, w.session_id)
        = (s.operator_id, s.site_id, s.entity_key, s.id)
"""
_WAITING = text(f"""
    SELECT m.booking_id, m.session_id, x.payload
    FROM public.booking_match m
    JOIN public.external_booking b ON (b.operator_id, b.site_id, b.entity_key, b.booking_id)
        = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
    CROSS JOIN LATERAL ({_LINE.format(name="b.source_booking_id")}) x
    WHERE NOT EXISTS (SELECT FROM public.match_decision d
                      WHERE d.booking_id = m.booking_id)
    ORDER BY m.created_at, m.booking_id
""")
_CHOICES = text("""
    SELECT DISTINCT r.payload->>'shift_code' AS shift,
           r.payload->>'booked_service' AS service, r.payload->>'payer_code' AS payer
    FROM public.import_row r
    JOIN public.import_batch b ON (b.operator_id, b.id) = (r.operator_id, r.batch_id)
    WHERE b.source = 'register' AND b.received_at > now() - interval '60 days'
""")


def add_walk_in(
    access: Access, subject: str, binding: Binding, key: UUID, request: WalkInRequest
) -> tuple[WalkInResult, bool]:
    site_code = access.read(subject, binding, ACTION)
    scope, keys = binding.scope, access.patients
    name = f"WALK-IN-{key.hex[:12].upper()}"
    day = request.service_date.isoformat()
    # One line of a roster, so that the same rules apply to it.
    line = io.StringIO()
    writer = csv.writer(line)
    writer.writerow(COLUMNS)
    writer.writerow(
        (
            name, site_code, day, request.shift_code, request.patient_ref,
            request.booked_service, request.payer_code,
        )
    )  # fmt: skip
    content = line.getvalue().encode()
    context = ImportContext(
        scope.operator_id, scope.site_id, scope.entity_id, site_code, SOURCE
    )
    checksum, _, rows, errors = parse_csv(context, content)
    if errors:
        fields = tuple(error.field for error in errors if error.field)
        raise Refused(422, "invalid_request", fields)
    (row,) = rows
    patient = keys.patient_id(scope.operator_id, row.patient_ref)

    def write(conn: Connection) -> None:
        lock_roster(conn, scope)
        check_patient_keys(conn, access)
        now = conn.execute(_TODAY).one()
        require_time(request.recorded_at, now.now, None)
        if not now.today - timedelta(days=1) <= request.service_date <= now.today:
            raise Refused(422, "wrong_day", ("service_date",))
        if conn.scalar(_BOOKED, {"patient": patient, "day": day}):
            raise Refused(409, "already_booked", ("patient_ref",))
        add_batch(
            conn, scope, keys, site_code, key, SOURCE, request.service_date, checksum,
            rows,
        )  # fmt: skip
        add_bookings(conn, scope, keys, SOURCE, rows)
        booking: UUID = conn.execute(
            text("""SELECT booking_id FROM public.external_booking
                WHERE source = :source AND source_booking_id = :name"""),
            {"source": SOURCE, "name": name},
        ).scalar_one()
        add_draft(
            conn, scope, booking=booking, patient=patient, batch=key, line=row.line,
            event=key, occurred=request.recorded_at,
        )  # fmt: skip
        conn.execute(
            _ADD, {"event": key, "reason": request.reason, "actor": scope.principal_id}
        )

    receipt, created = run_command(
        access, subject, binding, key, "roster.walk_in_added", request.recorded_at,
        # Never the reference of the patient. The session leads to it.
        {
            "service_date": day,
            "shift_code": row.shift_code,
            "reason": request.reason,
            "checksum": keys.mark(scope.operator_id, row.fingerprint),
        },
        write,
    )  # fmt: skip
    with scoped_transaction(access.engine, scope) as conn:
        session: UUID = conn.execute(
            text("SELECT id FROM public.care_session WHERE batch_id = :batch"),
            {"batch": key},
        ).scalar_one()
    result = WalkInResult(
        receipt=to_receipt(receipt), session_id=session, source_booking_id=name
    )
    return result, created


def decide_match(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    booking_id: UUID,
    request: MatchDecision,
) -> tuple[MatchResult, bool]:
    access.read(subject, binding, ACTION)
    scope = binding.scope

    def write(conn: Connection) -> None:
        lock_roster(conn, scope)
        require_time(request.decided_at, conn.execute(_TODAY).one().now, None)
        match = conn.execute(_MATCH, {"booking": booking_id}).one_or_none()
        if match is None:
            raise Refused(404, "not_found")
        try:
            conn.execute(
                _DECIDE,
                dict(
                    operator=scope.operator_id, site=scope.site_id,
                    entity=scope.entity_id, actor=scope.principal_id, event=key,
                    booking=booking_id, verdict=request.verdict, reason=request.reason,
                ),
            )  # fmt: skip
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code == "23505":
                raise Refused(409, "already_decided") from exc
            if code == "DC133":
                raise Refused(409, "walk_in_not_delivered", ("verdict",)) from exc
            raise
        if request.verdict == "other":
            add_draft(
                conn, scope, booking=booking_id, patient=match.patient,
                batch=match.batch_id, line=match.line, event=key,
                occurred=request.decided_at,
            )  # fmt: skip

    receipt, created = run_command(
        access, subject, binding, key, "roster.booking_matched", request.decided_at,
        {"booking_id": str(booking_id), "verdict": request.verdict, "reason": request.reason},
        write,
    )  # fmt: skip
    return MatchResult(receipt=to_receipt(receipt)), created


def _walk_in(row: Any, access: Access) -> WalkIn:
    booking = row.payload
    return WalkIn(
        session_id=row.session_id,
        source_booking_id=booking["source_booking_id"],
        service_date=date.fromisoformat(booking["service_date"]),
        shift_code=booking["shift_code"],
        patient_ref=access.patients.open(
            row.operator_id, row.batch_id, row.line, booking["patient_ref"]
        ),
        state=row.state,
        reason=row.reason,
        recorded_at=row.recorded_at,
        recorded_by=row.recorded_by,
        linked_booking=row.linked_booking,
    )


def read_walk_ins(access: Access, subject: str, binding: Binding) -> WalkIns:
    access.read(subject, binding, ACTION)
    with scoped_transaction(access.engine, binding.scope) as conn:
        today: date = conn.execute(_TODAY).one().today
        waiting = conn.execute(_WAITING).all()
        rows = conn.execute(
            text(
                _WALK_INS
                + """ WHERE r.payload->>'service_date' >= :since OR s.id = ANY(:waiting)
                ORDER BY w.created_at DESC, s.id"""
            ),
            {
                "since": (today - timedelta(days=7)).isoformat(),
                "waiting": [row.session_id for row in waiting],
            },
        ).all()
        choices = conn.execute(_CHOICES).all()
    found = {row.session_id: _walk_in(row, access) for row in rows}
    return WalkIns(
        today=today,
        walk_ins=tuple(found.values()),
        waiting=tuple(
            Match(
                booking_id=row.booking_id,
                source_booking_id=row.payload["source_booking_id"],
                shift_code=row.payload["shift_code"],
                booked_service=row.payload["booked_service"],
                payer_code=row.payload["payer_code"],
                walk_in=found[row.session_id],
            )
            for row in waiting
        ),
        shifts=tuple(sorted({row.shift for row in choices})[:100]),
        services=tuple(sorted({row.service for row in choices})[:100]),
        payers=tuple(sorted({row.payer for row in choices})[:100]),
    )
