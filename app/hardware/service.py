"""Register hardware, report a fault, and follow the replacement until it is tested."""

import json
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.hardware.contracts import (
    Hardware,
    HardwareBoard,
    HardwareCase,
    HardwareResult,
    ReplacementTested,
    SilentTablet,
)
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.contracts import Model
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

Step = Literal["add", "report", "acknowledge", "send", "close", "settle"]
# Proposed targets of the pilot, also on Sundays.
ACKNOWLEDGE_WITHIN = timedelta(minutes=30)
REPLACE_WITHIN = timedelta(hours=24)
ACTIONS: dict[Step, str] = {
    "add": "hardware.register",
    "settle": "hardware.register",
    "report": "hardware.report",
    "close": "hardware.report",
    "acknowledge": "hardware.supply",
    "send": "hardware.supply",
}
TESTS = {
    "tablet": ("scanned", "synced"),
    "scanner": ("scanned",),
    "printer": ("printed",),
}
_REFUSED = {
    "DC137": (404, "unknown_hardware"),
    "DC138": (409, "step_not_possible"),
    "DC139": (422, "time_in_future"),
    "DC140": (409, "no_such_spare"),
    "23505": (409, "tag_taken"),
}
_CHANGE = text("""
    SELECT public.change_hardware(:event, :step, CAST(:target AS uuid),
                                  CAST(:facts AS jsonb))
""")
_SILENT = text("""
    SELECT device_id, last_contact FROM (
        SELECT d.device_id, greatest(o.received_at, k.seen_at, (
                   SELECT max(e.received_at) FROM public.sync_result e
                   WHERE e.device_id = d.device_id)) AS last_contact
        FROM public.sync_device d
        JOIN public.observation o
          ON (o.operator_id, o.event_id) = (d.operator_id, d.enrolled_event_id)
        LEFT JOIN public.device_contact k ON k.device_id = d.device_id
        WHERE d.revoked_at IS NULL
    ) seen WHERE last_contact < clock_timestamp() - interval '24 hours'
    ORDER BY last_contact LIMIT 200
""")
_SEEN = text("""
    INSERT INTO public.device_contact AS k (operator_id, site_id, entity_id, device_id)
    VALUES (:operator, :site, :entity, :device)
    ON CONFLICT (operator_id, site_id, entity_key, device_id) DO UPDATE
    SET seen_at = clock_timestamp()
    WHERE k.seen_at < clock_timestamp() - interval '5 minutes'
""")


def late(case: Any) -> Literal["acknowledge", "replace"] | None:
    now: datetime = case["checked_at"]
    if (case["closed_at"] or now) > case["reported_at"] + REPLACE_WITHIN:
        return "replace"
    if (case["acknowledged_at"] or now) > case["reported_at"] + ACKNOWLEDGE_WITHIN:
        return "acknowledge"
    return None


def change(
    access: Access, subject: str, binding: Binding, key: UUID, step: Step,
    request: Model, at: datetime, target: UUID | None = None,
) -> tuple[HardwareResult, bool]:  # fmt: skip
    access.read(subject, binding, ACTIONS[step])
    facts = request.model_dump(mode="json", exclude={"recorded_at"})

    def write(conn: Connection) -> None:
        if isinstance(request, ReplacementTested):
            kind = conn.scalar(
                text("""SELECT kind FROM public.list_hardware_cases()
                    WHERE case_id = :target AND here"""),
                {"target": target},
            )
            if kind is None:
                raise Refused(404, "unknown_hardware")
            missing = tuple(t for t in TESTS[kind] if not facts[t])
            if missing:
                raise Refused(422, "test_missing", missing)
        try:
            conn.execute(
                _CHANGE,
                dict(event=key, step=step, target=target, facts=json.dumps(facts)),
            )
        except DBAPIError as exc:
            code = getattr(exc.orig, "sqlstate", None) or ""
            if code == "42501":
                raise PermissionError from exc
            if code in _REFUSED:
                raise Refused(*_REFUSED[code]) from exc
            raise

    receipt, created = run_command(
        access, subject, binding, key, f"hardware.{step}", at,
        {"target": str(target) if target else None, **facts}, write,
    )  # fmt: skip
    return HardwareResult(receipt=to_receipt(receipt)), created


def board(access: Access, subject: str, binding: Binding) -> HardwareBoard:
    access.read(subject, binding, "hardware.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        things = conn.execute(text("SELECT * FROM public.list_hardware()")).mappings()
        hardware = tuple(Hardware(**row) for row in things)
        rows = conn.execute(text("SELECT * FROM public.list_hardware_cases()"))
        cases = tuple(
            HardwareCase(
                **{k: v for k, v in row.items() if k != "checked_at"}, late=late(row)
            )
            for row in rows.mappings()
        )
        silent = conn.execute(_SILENT).mappings().all()
    return HardwareBoard(
        hardware=hardware,
        cases=cases,
        silent=tuple(SilentTablet(**row) for row in silent),
    )


def note_contact(access: Access, binding: Binding, device_id: UUID) -> None:
    """After the tablet got its lists, so only for one that works."""
    scope = binding.scope
    with scoped_transaction(access.engine, scope) as conn:
        conn.execute(
            _SEEN,
            dict(
                operator=scope.operator_id, site=scope.site_id, entity=scope.entity_id,
                device=device_id,
            ),
        )  # fmt: skip
