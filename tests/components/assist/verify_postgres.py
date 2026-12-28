"""Proposals, confirmations and the limits of the photo bot, under real grants."""

import hmac
import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.assist.bot import webhook
from app.assist.bot.contracts import PhoneEndRequest, PhoneRequest
from app.assist.bot.service import end_phone, enrol_phone, read_board, receive
from app.assist.gateway import Kind, StandIn, dot, hide
from app.assist.photos.contracts import PhotoReviewRequest
from app.assist.photos.service import (
    list_photos,
    read_evidence,
    read_photo,
    review_photo,
)
from app.finance.receipts.service import keep_file
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import BLAIR, PRIMARY

ANN, BOB, STRANGER = "+919800000001", "+919800000002", "+919800000009"


class Counting(StandIn):
    """Counts how often anybody asks it, because each question costs money."""

    def __init__(self) -> None:
        self.asked = 0

    def read(self, kind: Kind, content: bytes) -> object:
        self.asked += 1
        return super().read(kind, content)


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> dict[str, Binding]:
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT SELECT, INSERT ON public.extraction, public.extraction_review,
                public.bot_phone, public.bot_message, public.evidence_file TO scope_reader;
            GRANT UPDATE (ended_at, ended_by) ON public.bot_phone TO scope_reader;
            GRANT SELECT ON public.care_session TO scope_reader""")
        for n, (name, person, role) in enumerate(
            (
                ("nurse", PRIMARY.principal_id, "capture"),
                ("clerk", PRIMARY.principal_id, "billing"),
                ("manager", BLAIR, "manager"),
                ("other", BLAIR, "capture"),
            )
        ):
            grant = UUID(int=141_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (owner[0], grant, person, *owner[1:], role),
            )
            people[name] = Binding(
                subject=str(person), role=role,
                scope=Scope(owner[0], person, *owner[1:], grant),
            )  # fmt: skip
    return people


def label(serial: str, confidence: float = 0.9) -> bytes:
    return hide(dot(), "label", {"serial": {"value": serial, "confidence": confidence}})


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin)
    nurse, clerk, manager = people["nurse"], people["clerk"], people["manager"]
    access = Access(
        runtime,
        "demo",
        tuple(people.values()),
        FixedRoles(),
        patients=PatientKeys(synthetic=True),
    )
    reader = Counting()

    def now() -> datetime:
        return datetime.now(UTC)

    def ask(content: bytes, kind: Kind = "label", by: Binding = nurse) -> Any:
        return read_photo(
            access, by.subject, by, reader, uuid4(), now(), kind, content
        ).result.photo

    def review(photo: Any, by: Binding = nurse, **body: Any) -> Any:
        request = PhotoReviewRequest(
            reviewed_at=now(), **{"decision": "confirmed", **body}
        )
        done = review_photo(access, by.subject, by, uuid4(), photo.photo_id, request)
        return done.result.photo.review

    # A retry after a lost answer costs nothing, and the picture is not kept.
    key, at = uuid4(), now()
    first = [
        read_photo(
            access, nurse.subject, nurse, reader, key, at, "label", label("SYN-A1")
        )
        for _ in range(2)
    ]
    assert [d.created for d in first] == [True, False]
    assert first[0].result == first[1].result and reader.asked == 1
    photo = first[0].result.photo
    assert (photo.outcome, photo.model, photo.review) == ("proposed", "stand-in", None)
    refused(
        "command_conflict",
        lambda: read_photo(
            access, nurse.subject, nurse, reader, key, at, "label", label("SYN-B")
        ),
    )

    # Every field is confirmed by a person, once, also when nothing was wrong.
    refused("confirm_each_field", lambda: review(photo))
    refused(
        "confirm_each_field",
        lambda: review(photo, fields={"serial": "SYN-A1", "release": "yes"}),
    )
    refused(
        "unknown_session",
        lambda: review(photo, fields={"serial": "SYN-A1"}, session_id=uuid4()),
    )
    done = review(photo, fields={"serial": "SYN-A7"})
    assert (done.decision, done.fields[0].changed) == ("corrected", True)
    refused("already_decided", lambda: review(photo, fields={"serial": "SYN-A1"}))
    same = ask(label("SYN-A2"))
    assert review(same, fields={"serial": "SYN-A2"}).decision == "accepted"
    dark = ask(dot())
    assert dark.outcome == "unreadable" and not dark.fields
    refused("nothing_proposed", lambda: review(dark, fields={"serial": "X"}))
    assert review(dark, decision="rejected").decision == "rejected"
    down = ask(hide(dot(), "meter", {}, outage=True), "meter")
    assert down.outcome == "unavailable"
    refused("unknown_file_type", lambda: ask(b"<svg>"))

    # A bill is read from its kept photo, by finance only.
    bill = hide(
        dot(),
        "receipt",
        {"source_ref": "REC-9", "amount": "1250.00", "supplier": None},
    )
    kept = keep_file(access, clerk.subject, clerk, uuid4(), now(), bill)
    evidence = kept.result.evidence.evidence_id
    read = read_evidence(
        access, clerk.subject, clerk, reader, uuid4(), now(), evidence
    ).result.photo
    values = {f.name: f.value for f in read.fields}
    assert (values["amount"], values["supplier"]) == ("1250.00", None)
    for by, kind in ((nurse, "receipt"), (clerk, "label"), (manager, "label")):
        try:
            ask(label("SYN-1"), kind, by)  # type: ignore[arg-type]
        except PermissionError:
            continue
        raise AssertionError("Expected a denial")

    # Phones.
    def enrol(number: str, person: UUID) -> Any:
        body = PhoneRequest(enrolled_at=now(), number=number, person_id=person)
        return enrol_phone(access, manager.subject, manager, uuid4(), body)[0].phone

    ann = enrol(ANN, PRIMARY.principal_id)
    assert (ann.last_digits, ann.ended_at) == ("001", None)
    refused("number_in_use", lambda: enrol(ANN, BLAIR))
    refused("unknown_person", lambda: enrol(BOB, uuid4()))
    bob = enrol(BOB, BLAIR)
    ending = PhoneEndRequest(ended_at=now())

    def end() -> Any:
        return end_phone(
            access, manager.subject, manager, uuid4(), bob.phone_id, ending
        )[0].phone

    assert end().ended_at
    refused("not_enrolled", end)

    def send(
        number: str, name: str, group: bool = False, at: datetime | None = None
    ) -> Any:
        return receive(
            access, nurse.subject, nurse, reader, name, at or now(), number, group,
            label(f"BOT-{name}"),
        )  # fmt: skip

    # Nobody else reaches the service. Not a stranger, an ended phone or a group.
    before = reader.asked
    assert send(STRANGER, "s1").outcome == "unknown_sender"
    assert send(BOB, "b1").outcome == "ended_sender"
    assert send(ANN, "g1", group=True).outcome == "group_message"
    assert reader.asked == before
    # Six at the same moment: five are read. A repeated delivery costs nothing.
    at = now()
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda n: send(ANN, f"a{n}", at=at), range(6)))
    assert sorted(r.outcome for r in replies) == ["admitted"] * 5 + ["over_limit"]
    assert reader.asked == before + 5
    good = next(n for n, r in enumerate(replies) if r.outcome == "admitted")
    assert send(ANN, f"a{good}", at=at) == replies[good]
    assert reader.asked == before + 5
    late = next(r for r in replies if r.outcome == "over_limit")
    assert late.photo is None and "by hand" in late.text
    # The answer in the chat names no serial.
    assert "BOT-" not in replies[good].text
    refused("command_conflict", lambda: send(STRANGER, f"a{good}", at=at))

    # The sender finds the photos in the app, and a colleague does not.
    mine = list_photos(access, nurse.subject, nurse, "stand_in").photos
    assert sum(p.origin == "bot" for p in mine) == 5
    other = people["other"]
    assert not list_photos(access, other.subject, other, "stand_in").photos
    board = read_board(access, manager.subject, manager, "stand_in")
    assert {c.outcome: c.messages for c in board.counts} == {
        "admitted": 5, "ended_sender": 1, "group_message": 1,
        "over_limit": 1, "unknown_sender": 1,
    }  # fmt: skip

    # The same rules hold for a signed delivery in the form of the real service, also
    # when it comes twice. Its pictures come from a stand-in.
    def deliver(body: bytes, signature: str) -> list[str]:
        return [
            receive(
                access, nurse.subject, nurse, reader, one.message_id, one.sent_at,
                one.number, one.group, label(f"HOOK-{one.media_id}"),
            ).outcome
            for one in webhook.read("made-up", body, signature)
        ]  # fmt: skip

    given = [
        dict(id=f"wamid.{name}", timestamp=str(int(now().timestamp())),
             type="image", image={"id": name}, **more, **{"from": number[1:]})
        for name, number, more in (
            ("w1", STRANGER, {}), ("w2", BOB, {}), ("w3", ANN, {"group_id": "G"}),
            ("w4", ANN, {}),
        )
    ]  # fmt: skip
    change = dict(field="messages", value={"messages": given})
    hook = json.dumps({"entry": [{"changes": [change]}]}).encode()
    signature = "sha256=" + hmac.new(b"made-up", hook, "sha256").hexdigest()
    asked = reader.asked
    for _ in range(2):
        assert deliver(hook, signature) == [
            "unknown_sender", "ended_sender", "group_message", "over_limit",
        ]  # fmt: skip
    try:
        deliver(hook.replace(b"w4", b"w5"), signature)
    except webhook.NotSigned:
        pass
    else:
        raise AssertionError("A changed delivery was taken")
    assert reader.asked == asked

    # The database holds the limit by itself, and never the number of a phone.
    with admin.connect() as conn:
        mark: Any = conn.exec_driver_sql(
            "SELECT number_mark FROM bot_phone WHERE id = %s", (ann.phone_id,)
        ).scalar_one()
        dump: Any = conn.exec_driver_sql(
            """SELECT string_agg(o.payload::text, '') FROM observation o
               WHERE o.event_type LIKE 'assist.%%'"""
        ).scalar_one()
        assert ANN[1:] not in dump and "SYN-A1" not in dump
        event: Any = conn.exec_driver_sql(
            """SELECT event_id FROM observation WHERE event_type = 'assist.photo_read'
               ORDER BY received_at DESC LIMIT 1"""
        ).scalar_one()
    owner = (PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id)
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO bot_message (operator_id, site_id, entity_id, id,
                       number_mark, phone_id, outcome, actor_id)
                   VALUES (%s,%s,%s,%s,%s,%s,'admitted',%s)""",
                (*owner, event, mark, ann.phone_id, PRIMARY.principal_id),
            )
    except DBAPIError as error:
        assert getattr(error.orig, "sqlstate", None) == "DC149", error
    else:
        raise AssertionError("A sixth photo was let in")
    for engine, statement in (
        (runtime, "UPDATE extraction SET outcome = 'proposed'"),
        (admin, "DELETE FROM extraction_review"),
        (admin, "DELETE FROM bot_phone"),
        (admin, "UPDATE bot_phone SET ended_at = NULL, ended_by = NULL"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    print("Verified proposals that a person confirms, and five photos an hour.")
