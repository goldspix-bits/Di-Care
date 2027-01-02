"""Record one accepted dialyzer use with its actual kit, and read stock facts.

The use, components, movements, serial state, disposition, receipt, audit and
outbox entry commit together or not at all.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.identity.access import Access, Binding
from app.identity.scope import Scope, scoped_transaction
from app.sessions.lifecycle import Refused, State, require_time
from app.sessions.service import add_disposition, load_session, run_command, to_receipt
from app.stock.issue.contracts import (
    PUBLISHED,
    Kit,
    KitList,
    KitRecipe,
    LotList,
    LotView,
    Movement,
    PlannedComponent,
    Replacement,
    ReplacementRequest,
    SerialView,
    UsedComponent,
    UseRequest,
    UseResult,
    UseView,
)
from app.stock.issue.eligibility import Component, Lot, Unit, check_kit, check_unit
from app.stock.issue.ledger import (
    lock_lots,
    lock_serial,
    ownership_of,
    post,
    read_lots,
    set_serial_state,
)

MAX_LOTS = 50


@dataclass(frozen=True)
class Recorded:
    """`created` is false when an identical earlier command supplied the receipt."""

    result: UseResult
    created: bool


_LOCK_SESSION = text("""
    SELECT id, state, version, patient_ref FROM public.care_session
    WHERE id = :session FOR UPDATE
""")
_FACTS = text("""
    SELECT clock_timestamp() AS now,
           max(observed_at) FILTER (WHERE kind = 'started') AS started_at,
           max(observed_at) FILTER (WHERE kind IN ('completed', 'shortened')) AS ended_at,
           (SELECT business_date FROM public.observation WHERE event_id = :event) AS day,
           EXISTS (SELECT FROM public.serial_use WHERE session_id = :session) AS recorded
    FROM public.session_event WHERE session_id = :session
""")
_ADD_USE = text("""
    INSERT INTO public.serial_use
        (operator_id, site_id, entity_id, session_id, serial_id, use_no, patient_ref,
         capture, verification_kind, verified_by, event_id, actor_id)
    VALUES (:operator, :site, :entity, :session, :serial, :use_no, :patient,
            :capture, :verification, :actor, :event, :actor)
    RETURNING id
""")
# Only a replacement needs the newer columns.
_ADD_REPLACEMENT = text("""
    INSERT INTO public.serial_use
        (operator_id, site_id, entity_id, session_id, serial_id, use_no, patient_ref,
         capture, verification_kind, verified_by, event_id, actor_id, replaces,
         replaced_reason)
    VALUES (:operator, :site, :entity, :session, :serial, :use_no, :patient,
            :capture, :verification, :actor, :event, :actor, :replaces, :reason)
    RETURNING id
""")
_USED_HERE = text("""
    SELECT EXISTS (SELECT FROM public.serial_use
                   WHERE session_id = :session AND serial_id = :serial)
""")
_LAST_USE = text("""
    SELECT u.id, u.serial_id, s.serial, o.occurred_at FROM public.serial_use u
    JOIN public.serial_unit s ON (s.operator_id, s.site_id, s.entity_key, s.id)
        = (u.operator_id, u.site_id, u.entity_key, u.serial_id)
    JOIN public.observation o ON (o.operator_id, o.event_id) = (u.operator_id, u.event_id)
    WHERE u.session_id = :session ORDER BY u.created_at DESC LIMIT 1
""")
_ADD_COMPONENT = text("""
    INSERT INTO public.actual_component
        (operator_id, site_id, entity_id, id, use_id, line, lot_id, qty,
         substituted_for, substitution_reason, actor_id)
    VALUES (:operator, :site, :entity, :id, :use, :line, :lot, :quantity,
            :planned, :reason, :actor)
""")


def _checked_kit(
    conn: Connection, kit: Kit | None, lots: dict[UUID, Any], day: date
) -> list[Component]:
    if kit is None:
        return []
    planned = set(
        conn.scalars(
            text("""SELECT item_id FROM public.recipe_component
                WHERE recipe_id = :recipe"""),
            {"recipe": kit.recipe_id},
        )
    )
    if not planned:
        raise Refused(422, "unknown_recipe", ("kit.recipe_id",))
    components = [
        Component(
            line.line_id,
            line.lot_id,
            Decimal(line.quantity),
            line.substituted_for,
            line.substitution_reason,
        )
        for line in kit.components
    ]
    check_kit(
        components,
        {id: Lot(lot.item_id, lot.expiry, lot.labelled) for id, lot in lots.items()},
        planned,
        day,
    )
    return components


def apply_use(
    conn: Connection,
    scope: Scope,
    key: UUID,
    session_id: UUID,
    version: int | None,
    request: UseRequest | ReplacementRequest,
) -> None:
    """Accept one use on the caller's transaction, or refuse before any write.

    Without a version, the use counts whatever happened to the session since.
    """
    session = conn.execute(_LOCK_SESSION, {"session": session_id}).one_or_none()
    if session is None:
        raise Refused(404, "not_found")
    if version is not None and session.version != version:
        raise Refused(409, "stale_version", retry="after_refresh")
    state = State(session.state)
    if state is State.DRAFT:
        raise Refused(409, "session_not_started", retry="after_refresh")
    facts = conn.execute(_FACTS, {"session": session_id, "event": key}).one()
    # First, because a report from the future is no evidence of anything.
    require_time(request.occurred_at, facts.now, facts.started_at)
    if state in (State.CANCELLED, State.MISSED):
        raise Refused(409, "session_not_delivered")
    if facts.ended_at is not None and request.occurred_at > facts.ended_at:
        raise Refused(422, "after_session_end", ("occurred_at",))
    last = None
    if isinstance(request, ReplacementRequest):
        last = conn.execute(_LAST_USE, {"session": session_id}).one_or_none()
        if last is None:
            raise Refused(409, "use_not_recorded", retry="after_refresh")
        if request.replaces is not None and request.replaces != last.serial:
            # The reason was given for another dialyzer.
            raise Refused(409, "dialyzer_changed", retry="after_refresh")
        if request.occurred_at < last.occurred_at:
            raise Refused(422, "before_recorded_use", ("occurred_at",))
    elif facts.recorded:
        raise Refused(409, "use_already_recorded", retry="after_refresh")
    opened = request.kit.components if request.kit else ()
    lock_lots(conn, scope, [line.lot_id for line in opened])
    found = lock_serial(conn, request.serial)
    if found is None:
        raise Refused(422, "unknown_serial", ("serial",))
    row, history = found
    if last is not None and conn.scalar(
        _USED_HERE, {"session": session_id, "serial": row.id}
    ):
        raise Refused(409, "same_dialyzer", ("serial",))
    lots = read_lots(
        conn,
        [line.lot_id for line in opened] + ([row.lot_id] if row.lot_id else []),
    )
    ownership = check_unit(
        Unit(
            owner=row.owner,
            state=row.state,
            version=row.version,
            max_uses=row.max_uses,
            uses=history.uses,
            patient=row.patient_ref or history.patient,
            expiry=lots[row.lot_id].expiry if row.lot_id else None,
            in_use=history.in_use,
        ),
        patient=session.patient_ref,
        version=request.serial_version,
        day=facts.day,
        byo_checked=request.byo_check is not None,
    )
    components = _checked_kit(conn, request.kit, lots, facts.day)
    base = dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
    )
    use_no = history.uses + 1
    replaced = (
        {"replaces": last.id, "reason": request.reason}
        if last is not None and isinstance(request, ReplacementRequest)
        else {}
    )
    try:
        with conn.begin_nested():
            use_id = conn.scalar(
                _ADD_USE if last is None else _ADD_REPLACEMENT,
                dict(
                    **base,
                    session=session_id,
                    serial=row.id,
                    use_no=use_no,
                    patient=session.patient_ref,
                    capture=request.capture,
                    verification="byo_visual" if row.owner == "BYO" else "operator_lot",
                    event=key,
                    **replaced,
                ),
            )
    except DBAPIError as exc:
        # The database knows which reuse was approved when it happened.
        if getattr(exc.orig, "sqlstate", None) == "DC104":
            raise Refused(409, "reuse_not_approved", ("serial",)) from exc
        raise
    set_serial_state(conn, row, "EXHAUSTED" if use_no == row.max_uses else "AVAILABLE")
    if components:
        conn.execute(
            _ADD_COMPONENT,
            [
                dict(
                    **base,
                    id=line.line_id,
                    use=use_id,
                    line=number,
                    lot=line.lot_id,
                    quantity=line.quantity,
                    planned=line.substituted_for,
                    reason=line.substitution_reason,
                )
                for number, line in enumerate(components, 1)
            ],
        )
    movements: list[tuple[str, UUID, Decimal, UUID, UUID | None]] = [
        ("use", line.lot_id, line.quantity, line.line_id, None) for line in components
    ]
    if row.owner == "OPERATOR" and use_no == 1:
        movements.insert(0, ("issue", row.lot_id, Decimal(1), use_id, row.id))
    post(conn, scope, session_id, key, movements)
    if state is not State.STARTED and last is None:
        # The session ended before its scan arrived.
        add_disposition(conn, scope, session_id, ownership)


def record_use(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    version: int,
    request: UseRequest,
) -> Recorded:
    access.read(subject, binding, "session.record_use")
    scope = binding.scope

    def write(conn: Connection) -> None:
        apply_use(conn, scope, key, session_id, version, request)

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "session.use_recorded",
        request.occurred_at,
        {
            "session_id": str(session_id),
            "version": version,
            **request.model_dump(mode="json", exclude={"occurred_at"}),
        },
        write,
    )
    with scoped_transaction(access.engine, scope) as conn:
        use = load_use(conn, session_id)
        session = load_session(conn, session_id, access.patients)
    assert use is not None
    return Recorded(
        UseResult(receipt=to_receipt(receipt), use=use, session=session), created
    )


def replace_dialyzer(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    session_id: UUID,
    version: int,
    request: ReplacementRequest,
) -> Recorded:
    """Record the next dialyzer of a session. The one before stays on record."""
    access.read(subject, binding, "session.record_use")
    scope = binding.scope
    receipt, created = run_command(
        access, subject, binding, key, "session.dialyzer_replaced", request.occurred_at,
        {
            "session_id": str(session_id),
            "version": version,
            **request.model_dump(mode="json", exclude={"occurred_at"}),
        },
        lambda conn: apply_use(conn, scope, key, session_id, version, request),
    )  # fmt: skip
    with scoped_transaction(access.engine, scope) as conn:
        use = load_use(conn, session_id)
        session = load_session(conn, session_id, access.patients)
    assert use is not None
    return Recorded(
        UseResult(receipt=to_receipt(receipt), use=use, session=session), created
    )


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def load_use(conn: Connection, session_id: UUID) -> UseView | None:
    rows = conn.execute(
        text("""SELECT u.id, u.session_id, u.serial_id, s.serial, s.owner, u.use_no,
                   s.max_uses, u.capture, u.verification_kind, o.occurred_at, u.created_at,
                   o.payload->>'reason' AS reason
            FROM public.serial_use u
            JOIN public.serial_unit s
              ON (s.operator_id, s.site_id, s.entity_key, s.id)
                 = (u.operator_id, u.site_id, u.entity_key, u.serial_id)
            JOIN public.observation o
              ON (o.operator_id, o.event_id) = (u.operator_id, u.event_id)
            WHERE u.session_id = :session ORDER BY u.created_at"""),
        {"session": session_id},
    ).all()
    if not rows:
        return None
    row, *later = rows
    components = conn.execute(
        text("""SELECT c.id AS line_id, c.lot_id, l.lot_code, i.id AS item_id,
                   i.code AS item_code, i.base_unit, c.qty, c.substituted_for,
                   c.substitution_reason
            FROM public.actual_component c
            JOIN public.stock_lot l ON (l.operator_id, l.site_id, l.entity_key, l.id)
                 = (c.operator_id, c.site_id, c.entity_key, c.lot_id)
            JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
                 = (l.operator_id, l.site_id, l.entity_key, l.item_id)
            JOIN public.serial_use u ON (u.operator_id, u.site_id, u.entity_key, u.id)
                 = (c.operator_id, c.site_id, c.entity_key, c.use_id)
            WHERE u.session_id = :session ORDER BY u.created_at, c.line"""),
        {"session": session_id},
    )
    movements = conn.execute(
        text("""SELECT kind, lot_id, qty_signed FROM public.stock_movement
            WHERE session_id = :session AND kind IN ('issue', 'use')
            ORDER BY created_at, line"""),
        {"session": session_id},
    )
    return UseView(
        use_id=row.id,
        session_id=row.session_id,
        serial_id=row.serial_id,
        serial=row.serial,
        use_no=row.use_no,
        max_uses=row.max_uses,
        ownership=ownership_of(row.owner, row.use_no),
        capture=row.capture,
        verification=row.verification_kind,
        occurred_at=row.occurred_at,
        recorded_at=row.created_at,
        components=tuple(
            UsedComponent(
                quantity=_number(line.qty),
                **{k: v for k, v in line._mapping.items() if k != "qty"},
            )
            for line in components
        ),
        movements=tuple(
            Movement(kind=m.kind, lot_id=m.lot_id, quantity=_number(m.qty_signed))
            for m in movements
        ),
        replacements=tuple(
            Replacement(
                serial=other.serial,
                use_no=other.use_no,
                max_uses=other.max_uses,
                ownership=ownership_of(other.owner, other.use_no),
                capture=other.capture,
                reason=other.reason,
                occurred_at=other.occurred_at,
            )
            for other in later
        ),
    )


def read_use(
    access: Access, subject: str, binding: Binding, session_id: UUID
) -> UseView:
    access.read(subject, binding, "session.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        load_session(conn, session_id, access.patients)
        use = load_use(conn, session_id)
    if use is None:
        raise Refused(404, "use_not_recorded")
    return use


# A unit that was sent away and came back has an older row as well.
BY_SERIAL = """WHERE s.normalized_serial = :serial
    ORDER BY (s.state = 'SENT'), s.created_at DESC LIMIT 1"""


def load_serials(
    conn: Connection, where: str, params: dict[str, object]
) -> tuple[SerialView, ...]:
    """`where` is fixed text of this application, never input."""
    rows = conn.execute(
        text(
            """
                SELECT s.id AS serial_id, s.serial, s.owner, s.state, s.version, s.max_uses,
                       h.uses, h.in_use, coalesce(s.patient_ref, h.patient) AS patient_id,
                       i.code AS item_code, l.lot_code, l.expiry
                FROM public.serial_unit s
                LEFT JOIN public.stock_lot l
                  ON (l.operator_id, l.site_id, l.entity_key, l.id)
                     = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                LEFT JOIN public.stock_item i
                  ON (i.operator_id, i.site_id, i.entity_key, i.id)
                     = (l.operator_id, l.site_id, l.entity_key, l.item_id)
                CROSS JOIN LATERAL (
                    SELECT count(*) AS uses, (array_agg(u.patient_ref))[1] AS patient,
                           coalesce(bool_or(c.state = 'started'), false) AS in_use
                    FROM public.serial_use u
                    JOIN public.care_session c
                      ON (c.operator_id, c.site_id, c.entity_key, c.id)
                         = (u.operator_id, u.site_id, u.entity_key, u.session_id)
                    WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                          = (s.operator_id, s.site_id, s.entity_key, s.id)
                ) h
                """
            + where
        ),
        params,
    ).all()
    return tuple(
        SerialView.model_validate(
            dict(row._mapping)
            if row.state not in PUBLISHED
            else {
                **row._mapping,
                "state": PUBLISHED[row.state],
                "detail": None if row.state == "SENT" else row.state,
                "sent_away": row.state == "SENT",
            }
        )
        for row in rows
    )


def read_serial(
    access: Access, subject: str, binding: Binding, serial: str
) -> SerialView:
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        found = load_serials(conn, BY_SERIAL, {"serial": serial})
    if not found:
        raise Refused(404, "not_found")
    return found[0]


def load_lots(
    conn: Connection, where: str, params: dict[str, object]
) -> tuple[LotView, ...]:
    """`where` is fixed text of this application, never input."""
    rows = conn.execute(
        text(
            """
                SELECT l.id AS lot_id, l.lot_code, l.item_id, i.code AS item_code,
                       i.base_unit, l.expiry, EXISTS (
                           SELECT FROM public.serial_unit s
                           WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                                 = (l.operator_id, l.site_id, l.entity_key, l.id)
                       ) AS labelled
                FROM public.stock_lot l
                JOIN public.stock_item i ON (i.operator_id, i.site_id, i.entity_key, i.id)
                     = (l.operator_id, l.site_id, l.entity_key, l.item_id)
                """
            + where
            + ' ORDER BY i.code COLLATE "C", l.id LIMIT :limit'
        ),
        params,
    ).all()
    return tuple(LotView.model_validate(dict(row._mapping)) for row in rows)


def find_lots(access: Access, subject: str, binding: Binding, code: str) -> LotList:
    """Two items may share a printed lot code, so the caller may have to choose."""
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        lots = load_lots(
            conn,
            "WHERE l.lot_code = :code",
            {"code": code.strip(), "limit": MAX_LOTS},
        )
    return LotList(lots=lots)


def load_kits(conn: Connection) -> KitList:
    rows: list[Any] = list(
        conn.execute(
            text("""
                SELECT r.id, r.code, r.revision, c.line, c.item_id,
                       i.code AS item_code, i.base_unit, c.qty
                FROM (SELECT DISTINCT ON (code) * FROM public.kit_recipe
                      ORDER BY code, revision DESC) r
                JOIN public.recipe_component c
                  ON (c.operator_id, c.site_id, c.entity_key, c.recipe_id)
                     = (r.operator_id, r.site_id, r.entity_key, r.id)
                JOIN public.stock_item i
                  ON (i.operator_id, i.site_id, i.entity_key, i.id)
                     = (c.operator_id, c.site_id, c.entity_key, c.item_id)
                ORDER BY r.code COLLATE "C", c.line""")
        )
    )
    recipes = {row.id: row for row in rows}
    return KitList(
        kits=tuple(
            KitRecipe(
                recipe_id=recipe.id,
                code=recipe.code,
                revision=recipe.revision,
                components=tuple(
                    PlannedComponent(
                        line=row.line,
                        item_id=row.item_id,
                        item_code=row.item_code,
                        base_unit=row.base_unit,
                        quantity=_number(row.qty),
                    )
                    for row in rows
                    if row.id == recipe.id
                ),
            )
            for recipe in recipes.values()
        )
    )


def read_kits(access: Access, subject: str, binding: Binding) -> KitList:
    access.read(subject, binding, "stock.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        return load_kits(conn)
