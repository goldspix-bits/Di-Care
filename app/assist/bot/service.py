"""Decide on a message before any reading service hears of it."""

from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.assist.bot.contracts import (
    BotBoard,
    BotCount,
    BotReply,
    Phone,
    PhoneEndRequest,
    PhoneRequest,
    PhoneResult,
)
from app.assist.gateway import Reader
from app.assist.photos.service import Route, read_photo
from app.finance.receipts.service import media_type
from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.sessions.lifecycle import Refused
from app.sessions.service import run_command, to_receipt

_PHONE = """
    SELECT id AS phone_id, last_digits, person_id, created_at AS enrolled_at, ended_at
    FROM public.bot_phone"""
_BY_HAND = "Enter the serial by hand in the app. That always works."
_ANSWERS = {
    "unknown_sender": "This number is not enrolled. Ask your manager.",
    "ended_sender": "This number is no longer enrolled. Ask your manager.",
    "over_limit": f"Five photos in one hour are the limit. {_BY_HAND}",
    "group_message": "Write to the bot directly. Messages in groups do not count.",
}
_READ_ANSWERS = {
    "proposed": "Read. Open Photos in the app, and compare it with the label.",
    "unreadable": f"This photo cannot be read. {_BY_HAND}",
    "unavailable": f"Photos cannot be read now. {_BY_HAND}",
}


def _mark(access: Access, binding: Binding, number: str) -> str:
    return access.patients.mark(
        binding.scope.operator_id, sha256(f"phone:{number}".encode()).hexdigest()
    )


def _base(binding: Binding, key: UUID) -> dict[str, Any]:
    scope = binding.scope
    return dict(
        operator=scope.operator_id,
        site=scope.site_id,
        entity=scope.entity_id,
        actor=scope.principal_id,
        id=key,
    )


def _phone(access: Access, binding: Binding, phone_id: UUID) -> Phone:
    with scoped_transaction(access.engine, binding.scope) as conn:
        row = conn.execute(text(_PHONE + " WHERE id = :id"), {"id": phone_id})
        return Phone(**row.mappings().one())


def enrol_phone(
    access: Access, subject: str, binding: Binding, key: UUID, request: PhoneRequest
) -> tuple[PhoneResult, bool]:
    access.read(subject, binding, "assist.phone.manage")
    mark = _mark(access, binding, request.number)

    def write(conn: Connection) -> None:
        try:
            conn.execute(
                text("""INSERT INTO public.bot_phone (operator_id, site_id, entity_id,
                            id, number_mark, last_digits, person_id, actor_id)
                        VALUES (:operator, :site, :entity, :id, :mark, :last, :person,
                            :actor)"""),
                dict(
                    _base(binding, key),
                    mark=mark,
                    last=request.number[-3:],
                    person=request.person_id,
                ),
            )
        except DBAPIError as exc:
            state = getattr(exc.orig, "sqlstate", None)
            if state == "23503":
                raise Refused(422, "unknown_person", ("person_id",)) from exc
            if state == "23505":
                raise Refused(409, "number_in_use", retry="never") from exc
            raise

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.phone_enrolled",
        request.enrolled_at,
        # Never the number itself.
        {"number_mark": mark, "person_id": str(request.person_id)},
        write,
    )
    phone = _phone(access, binding, receipt.event_id)
    return PhoneResult(receipt=to_receipt(receipt), phone=phone), created


def end_phone(
    access: Access,
    subject: str,
    binding: Binding,
    key: UUID,
    phone_id: UUID,
    request: PhoneEndRequest,
) -> tuple[PhoneResult, bool]:
    access.read(subject, binding, "assist.phone.manage")

    def write(conn: Connection) -> None:
        done = conn.execute(
            text("""UPDATE public.bot_phone SET ended_at = clock_timestamp(),
                        ended_by = :actor
                    WHERE id = :phone AND ended_at IS NULL"""),
            {"actor": binding.scope.principal_id, "phone": phone_id},
        )
        if done.rowcount != 1:
            raise Refused(409, "not_enrolled", retry="after_refresh")

    receipt, created = run_command(
        access,
        subject,
        binding,
        key,
        "assist.phone_ended",
        request.ended_at,
        {"phone_id": str(phone_id)},
        write,
    )
    phone = _phone(access, binding, phone_id)
    return PhoneResult(receipt=to_receipt(receipt), phone=phone), created


def receive(
    access: Access,
    subject: str,
    binding: Binding,
    reader: Reader,
    message_id: str,
    sent_at: datetime,
    number: str,
    group: bool,
    content: bytes,
) -> BotReply:
    """One message, once. Its own id makes a repeated delivery harmless.

    The connection to a messaging service calls this with an account of its own.
    """
    access.read(subject, binding, "assist.bot.receive")
    key = uuid5(binding.scope.operator_id, f"bot:{message_id}")
    mark = _mark(access, binding, number)
    fingerprint = access.patients.mark(
        binding.scope.operator_id, sha256(content).hexdigest()
    )

    def admit(conn: Connection) -> None:
        # Two messages of one number wait for each other, so the count is exact.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 41))"),
            {"name": f"{binding.scope.operator_id}{mark}"},
        )
        phone = conn.execute(
            text("""SELECT id, ended_at FROM public.bot_phone WHERE number_mark = :mark
                    ORDER BY ended_at DESC NULLS FIRST LIMIT 1"""),
            {"mark": mark},
        ).one_or_none()
        recent = conn.scalar(
            text("""SELECT count(*) FROM public.bot_message
                    WHERE number_mark = :mark AND outcome = 'admitted'
                      AND created_at > clock_timestamp() - interval '1 hour'"""),
            {"mark": mark},
        )
        outcome = (
            "group_message"
            if group
            else "unknown_sender"
            if phone is None
            else "ended_sender"
            if phone.ended_at
            else "over_limit"
            if (recent or 0) >= 5
            else "admitted"
        )
        conn.execute(
            text("""INSERT INTO public.bot_message (operator_id, site_id, entity_id, id,
                        number_mark, phone_id, outcome, actor_id)
                    VALUES (:operator, :site, :entity, :id, :mark, :phone, :outcome,
                        :actor)"""),
            dict(
                _base(binding, key),
                mark=mark,
                phone=phone.id if phone else None,
                outcome=outcome,
            ),
        )

    run_command(
        access,
        subject,
        binding,
        key,
        "assist.bot_message",
        sent_at,
        {"number_mark": mark, "group": group, "fingerprint": fingerprint},
        admit,
    )
    with scoped_transaction(access.engine, binding.scope) as conn:
        outcome: Any = conn.execute(
            text("SELECT outcome FROM public.bot_message WHERE id = :id"), {"id": key}
        ).scalar_one()
    if outcome != "admitted":
        return BotReply(outcome=outcome, text=_ANSWERS[outcome], photo=None)
    if media_type(content) is None:
        answer = _READ_ANSWERS["unreadable"]
        return BotReply(outcome=outcome, text=answer, photo=None)
    photo = read_photo(
        access,
        subject,
        binding,
        reader,
        uuid5(key, "photo"),
        sent_at,
        "label",
        content,
        "bot",
        key,
    ).result.photo
    return BotReply(outcome=outcome, text=_READ_ANSWERS[photo.outcome], photo=photo)


def read_board(
    access: Access, subject: str, binding: Binding, route: Route
) -> BotBoard:
    access.read(subject, binding, "assist.phone.manage")
    with scoped_transaction(access.engine, binding.scope) as conn:
        phones = conn.execute(
            text(_PHONE + " ORDER BY ended_at DESC NULLS FIRST, created_at LIMIT 200")
        )
        listed = tuple(Phone(**row) for row in phones.mappings())
        counts = conn.execute(
            text("""SELECT outcome, count(*) AS messages FROM public.bot_message
                    WHERE created_at > clock_timestamp() - interval '7 days'
                    GROUP BY outcome ORDER BY outcome""")
        )
        return BotBoard(
            route=route,
            phones=listed,
            counts=tuple(BotCount(**row) for row in counts.mappings()),
        )
