"""Take pictures of a display, and compare them with what people wrote down."""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.assist.camera.contracts import (
    CameraImage,
    CameraOutcome,
    CameraResult,
    CameraTrial,
    CameraTrials,
)
from app.assist.camera.policy import Camera
from app.assist.gateway import Reader, Unavailable, Unreadable, propose
from app.finance.receipts.service import media_type
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

_VALUE = re.compile(r"[0-9]{1,14}(\.[0-9]{1,6})?")
_NEAR = timedelta(minutes=30)


@dataclass(frozen=True)
class Taken:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: CameraResult
    created: bool


def _here(cameras: tuple[Camera, ...], binding: Binding) -> tuple[Camera, ...]:
    scope = binding.scope
    return tuple(
        camera
        for camera in cameras
        if (camera.operator_id, camera.site_id, camera.entity_id)
        == (scope.operator_id, scope.site_id, scope.entity_id)
    )


def _unit(conn: Connection, meter_id: UUID) -> str:
    unit = conn.scalar(
        text("SELECT unit FROM public.asset_meter WHERE id = :id"), {"id": meter_id}
    )
    if not isinstance(unit, str):
        raise Refused(409, "unknown_meter", retry="never")
    return unit


def _look(
    reader: Reader, camera: Camera, unit: str, content: bytes
) -> tuple[CameraOutcome, str | None, float | None]:
    try:
        found = propose(reader, "meter", content)
    except Unavailable:
        return "unavailable", None, None
    except Unreadable:
        return "unreadable", None, None
    value, shown = found["value"], found["unit"].value
    # A value without its unit, with another one or in doubt is no value.
    if (
        value.value is None
        or not _VALUE.fullmatch(value.value)
        or shown != unit
        or value.confidence is None
        or value.confidence < camera.sure
    ):
        return "ambiguous", None, value.confidence
    return "read", value.value, value.confidence


def take_image(
    access: Access,
    subject: str,
    binding: Binding,
    reader: Reader,
    cameras: tuple[Camera, ...],
    key: UUID,
    name: str,
    taken_at: datetime,
    content: bytes,
) -> Taken:
    access.read(subject, binding, "assist.camera.send")
    camera = next((c for c in _here(cameras, binding) if c.name == name), None)
    if camera is None:
        raise Refused(404, "unknown_camera")
    if media_type(content) is None:
        raise Refused(422, "unknown_file_type", retry="never")
    scope = binding.scope
    fingerprint = access.patients.mark(
        scope.operator_id, hashlib.sha256(content).hexdigest()
    )
    with scoped_transaction(access.engine, scope) as conn:
        unit = _unit(conn, camera.meter_id)
        clock: Any = conn.execute(
            text("""SELECT clock_timestamp() AS now, EXISTS (
                        SELECT FROM public.camera_image WHERE id = :id) AS known"""),
            {"id": key},
        ).one()
    if taken_at > clock.now + timedelta(minutes=2):
        raise Refused(422, "time_in_future", ("taken_at",))
    outcome: CameraOutcome = "stale"
    value: str | None = None
    confidence: float | None = None
    started = monotonic()
    # An old picture never reaches the service, and neither does a retry.
    if not clock.known and clock.now - taken_at <= timedelta(
        minutes=camera.fresh_minutes
    ):
        outcome, value, confidence = _look(reader, camera, unit, content)
    took = int((monotonic() - started) * 1000)

    def write(conn: Connection) -> None:
        conn.execute(
            text("""INSERT INTO public.camera_image (operator_id, site_id, entity_id,
                        id, camera, meter_id, taken_at, outcome, value, confidence,
                        model, fingerprint, took_ms, actor_id)
                    VALUES (:operator, :site, :entity, :id, :camera, :meter, :taken,
                        :outcome, :value, :confidence, :model, :fingerprint, :took,
                        :actor)"""),
            dict(
                operator=scope.operator_id,
                site=scope.site_id,
                entity=scope.entity_id,
                actor=scope.principal_id,
                id=key,
                camera=name,
                meter=camera.meter_id,
                taken=taken_at,
                outcome=outcome,
                value=value,
                confidence=confidence,
                model=reader.model,
                fingerprint=fingerprint,
                took=took,
            ),
        )

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.camera_image",
        taken_at,
        {"camera": name, "fingerprint": fingerprint},
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        saved: Any = conn.execute(
            text("SELECT outcome FROM public.camera_image WHERE id = :id"),
            {"id": receipt.event_id},
        ).scalar_one()
    return Taken(CameraResult(receipt=to_receipt(receipt), outcome=saved), created)


def gaps(
    taken: list[datetime], start: datetime, end: datetime, every: timedelta
) -> tuple[datetime, ...]:
    """The start of each stretch in which a picture was due and none was taken."""
    missing = []
    at = start
    while at + every <= end:
        if not any(at <= moment < at + every for moment in taken):
            missing.append(at)
        at += every
    return tuple(missing)


def read_trials(
    access: Access, subject: str, binding: Binding, cameras: tuple[Camera, ...]
) -> CameraTrials:
    access.read(subject, binding, "assist.camera.read")
    found = []
    with scoped_transaction(access.engine, binding.scope) as conn:
        now: Any = conn.scalar(text("SELECT clock_timestamp()"))
        for camera in _here(cameras, binding):
            unit = _unit(conn, camera.meter_id)
            rows = conn.execute(
                text("""
                    SELECT i.id AS image_id, i.taken_at, i.outcome,
                           trim_scale(i.value)::text AS value,
                           trim_scale(h.value)::text AS by_hand,
                           h.captured_at AS by_hand_at, i.value = h.value AS same
                    FROM public.camera_image i
                    LEFT JOIN LATERAL (
                        SELECT r.value, r.captured_at FROM public.asset_reading r
                        WHERE (r.operator_id, r.site_id, r.entity_key, r.meter_id)
                              = (i.operator_id, i.site_id, i.entity_key, i.meter_id)
                          AND r.review IS NULL
                          AND r.captured_at BETWEEN i.taken_at - :near
                                                AND i.taken_at + :near
                        ORDER BY abs(extract(epoch FROM r.captured_at - i.taken_at))
                        LIMIT 1) h ON true
                    WHERE i.camera = :camera AND i.meter_id = :meter
                      AND i.taken_at > clock_timestamp() - interval '24 hours'
                    ORDER BY i.taken_at DESC, i.id LIMIT 300"""),
                {"camera": camera.name, "meter": camera.meter_id, "near": _NEAR},
            )
            images = tuple(CameraImage(**row) for row in rows.mappings())
            compared = [i for i in images if i.outcome == "read" and i.by_hand]
            every = timedelta(minutes=camera.every_minutes)
            found.append(
                CameraTrial(
                    camera=camera.name,
                    meter_id=camera.meter_id,
                    unit=unit,
                    every_minutes=camera.every_minutes,
                    images=images,
                    gaps=gaps(
                        [image.taken_at for image in images],
                        now - every * (timedelta(hours=24) // every),
                        now,
                        every,
                    ),
                    compared=len(compared),
                    exact=sum(bool(image.same) for image in compared),
                )
            )
    return CameraTrials(trials=tuple(found))
