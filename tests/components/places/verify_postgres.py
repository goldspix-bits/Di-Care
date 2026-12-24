"""Add a place with two people, and version its name and look, under real grants."""

import base64
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.proof import Evidence, issue_proof
from app.identity.scope import scoped_transaction
from app.people.contracts import AccessEnd
from app.people.first import name_first
from app.people.service import end_access
from app.places.contracts import (
    Look,
    NewSite,
    PlaceDecision,
    PlaceRequest,
    SettingsChange,
    SettingsRestore,
)
from app.places.service import (
    decide_place,
    named_places,
    read_place,
    request_place,
    save_settings,
)
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import PRIMARY, denied

GRANTS = """
    GRANT SELECT ON public.place_request, public.place_decision, public.place_setting
        TO scope_reader;
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON public.step_up_proof TO scope_reader;
    GRANT EXECUTE ON FUNCTION public.account_assignments(text, text),
        public.end_access(uuid, uuid, text), public.account_places(text, text),
        public.save_place_setting(uuid, integer, text, text, text, text, integer),
        public.request_place(uuid, text, text, text, text, text, text, text),
        public.decide_place(uuid, uuid, text, uuid, text) TO scope_reader
"""
LOGO = base64.b64encode(b"\x89PNG\r\n\x1a\nsynthetic").decode()


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def verify(admin: Engine, runtime: Engine) -> None:
    operator, site, place, run = (
        PRIMARY.operator_id,
        PRIMARY.site_id,
        uuid4(),
        uuid4().hex[:8],
    )
    asha, bela = f"asha-{run}", f"bela-{run}"
    with admin.begin() as conn:
        conn.exec_driver_sql(GRANTS)
        conn.exec_driver_sql(
            "INSERT INTO billing_entity VALUES (%s,%s,%s)",
            (operator, place, str(place)),
        )
        conn.exec_driver_sql(
            "INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, site, place)
        )
    name_first(admin, operator, site, place, "demo", [asha, bela], 30)
    access = Access(runtime, "demo", (), FixedRoles(), from_database=True)
    (a,), (b,) = access.held(asha), access.held(bela)
    nurse = Binding(subject=str(PRIMARY.principal_id), role="capture", scope=PRIMARY)

    def now() -> datetime:
        return datetime.now(UTC)

    def look(name: str = "North Centre", **more: Any) -> Look:
        fields = dict(place_name=name, brand_name="Synthetic Care", colour="#123456")
        return Look(**{**fields, **more})

    def save(base: int, by: Binding = a, key: UUID | None = None, **more: Any) -> bool:
        request = SettingsChange(changed_at=AT, base_revision=base, look=look(**more))
        return save_settings(access, by.subject, by, key or uuid4(), request)[1]

    def back(base: int, revision: int) -> None:
        request = SettingsRestore(
            changed_at=now(), base_revision=base, revision=revision
        )
        save_settings(access, bela, b, uuid4(), request)

    # Every version stays, and nobody overwrites what they have not seen.
    AT = now()
    key = uuid4()
    assert [save(0, key=key, logo=LOGO), save(0, key=key, logo=LOGO)] == [True, False]
    refused("settings_changed", lambda: save(0))
    save(1, name="North Centre 2", colour="#654321")
    refused("not_found", lambda: back(2, 9))
    back(2, 1)
    found = read_place(access, asha, a).revisions
    assert [(r.revision, r.place_name, r.colour, r.restored_from) for r in found] == [
        (3, "North Centre", "#123456", 1), (2, "North Centre 2", "#654321", None),
        (1, "North Centre", "#123456", None),
    ]  # fmt: skip
    assert (found[0].logo, found[1].logo) == (LOGO, None)
    with denied():
        save_settings(
            access, nurse.subject, nurse, uuid4(),
            SettingsChange(changed_at=now(), base_revision=0, look=look()),
        )  # fmt: skip

    def race(n: int) -> str:
        try:
            save(3, name=f"Race {n}")
        except Refused as error:
            return error.code
        return "saved"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, range(2))) == ["saved", "settings_changed"]

    def ask(
        site_code: str | None = None, entity: Any = "new", code: str | None = None,
        zone: str = "Asia/Kolkata", by: Binding = a,
    ) -> UUID:  # fmt: skip
        new = (
            NewSite(code=site_code, region_code="south", timezone=zone)
            if site_code
            else None
        )
        done, _ = request_place(
            access, by.subject, by, uuid4(),
            PlaceRequest(
                requested_at=now(), place_name="South Centre", site=new, entity=entity,
                entity_code=code, reason="second_centre",
            ),
        )  # fmt: skip
        return done.receipt.event_id

    def decide(
        target: UUID, by: Binding = b, verdict: Literal["approve", "reject"] = "approve",
        given: UUID | None = None,
    ) -> None:  # fmt: skip
        if given is None:
            with scoped_transaction(runtime, by.scope) as conn:
                given = issue_proof(
                    conn, by.scope, "access.decide", f"place/{target}",
                    Evidence("mfa", now()),
                ).proof_id  # fmt: skip
        decide_place(
            access, by.subject, by, uuid4(), target,
            PlaceDecision(
                decided_at=now(), verdict=verdict, reason="checked", proof_id=given
            ),
        )  # fmt: skip

    def rows(table: str) -> int:
        with admin.connect() as conn:
            return int(
                conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
            )

    # A place needs two people, and nothing exists before.
    made = ("region", "site", "billing_entity", "site_entity", "assignment")
    before = [rows(table) for table in made]
    refused("unknown_timezone", lambda: ask(f"S-{run}", "none", zone="Mars/Base"))
    wanted = ask(f"S-{run}", "new", f"E-{run}")
    refused("not_independent", lambda: decide(wanted, by=a))
    refused("step_up_required", lambda: decide(wanted, given=uuid4()))
    assert [rows(table) for table in made] == before
    decide(wanted)
    refused("already_decided", lambda: decide(wanted, verdict="reject"))
    grown = [rows(table) - n for table, n in zip(made, before, strict=True)]
    assert grown[1:] == [1, 1, 1, 2] and grown[0] in (0, 1)

    # Both people run it from the start, and see its name when they choose.
    for person in (asha, bela):
        held = access.held(person)
        assert [x.role for x in held] == ["admin", "admin"]
        named = named_places(access, person, access.contexts(person))
        assert {(p.place_name, p.site_code) for p in named} >= {
            ("South Centre", f"S-{run}")
        }
        assert len(named) == 2
    (south,) = (x for x in access.held(asha) if x.scope.entity_id != place)
    assert named_places(access, asha, [a.selection])[0].entity_id == place
    (first,) = read_place(access, asha, south).revisions
    assert (first.revision, first.brand_name) == (1, "Synthetic Care")
    assert not read_place(access, asha, south).requests

    # A code is used once. A new entity can join the same site.
    again = ask(f"S-{run}", "none")
    refused("code_in_use", lambda: decide(again))
    partner = ask(code=f"P-{run}")
    decide(partner)
    assert len(access.held(asha)) == 3
    decide(ask(f"T-{run}", "same"))
    same = ask(f"U-{run}", "none")
    decide(same, verdict="reject")
    waiting = {r.request_id for r in read_place(access, bela, b).requests}
    assert waiting == {again}

    # Whoever lost the role gets no new place by an old request.
    late = ask(f"V-{run}", "none", by=b)
    decide(late, by=a, verdict="reject")
    gone = ask(f"W-{run}", "none", by=a)
    end_access(
        access, bela, b, uuid4(), a.scope.assignment_id,
        AccessEnd(ended_at=now(), reason="left"),
    )  # fmt: skip
    refused("requester_left", lambda: decide(gone))
    for table in ("place_request", "place_decision", "place_setting"):
        with admin.connect() as conn, denied("55000"):
            conn.exec_driver_sql(f"DELETE FROM {table}")
    print("Verified new places by two people, and every version of name and look.")
