"""Set up an empty database as the install guide says, twice, without a difference."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine, text

from app.identity.access import Access, FixedRoles
from app.jobs.weekly import make_due
from app.names.service import read_names
from app.people.first import name_first_in
from app.setup.__main__ import LOGINS, prepare
from app.setup.centre import Centre, NotPossible, add_first_place, equip

ISSUER = "https://login.example/realms/di-care"
CENTRE: dict[str, Any] = {
    "site_code": "SYN-1",
    "region_code": "MADE-UP",
    "timezone": "Asia/Kolkata",
    "entity_code": "SYN-1-CARE",
    "loops": [
        {
            "name": "RO-A",
            "release_minutes": 720,
            "limits": [
                {"kind": "tds", "unit": "ppm", "maximum": 50, "max_age_minutes": 720}
            ],
            "stations": ["Bay 1", "Bay 2"],
        }
    ],
    "meters": [{"name": "Electricity meter", "kind": "power", "unit": "kWh"}],
}


def centre(**more: object) -> Centre:
    return Centre.model_validate_json(json.dumps({**CENTRE, **more}))


def verify(owner: Engine) -> None:
    """`owner` is the superuser of an empty database."""
    first = {name: uuid4().hex * 2 for name in LOGINS}
    prepare(owner, first)
    second = {name: uuid4().hex * 2 for name in LOGINS}
    prepare(owner, second)

    with owner.begin() as conn:
        operator, site, entity = add_first_place(conn, centre())
        people = [str(uuid4()), str(uuid4())]
        name_first_in(conn, operator, site, entity, ISSUER, people, 90)
        made = equip(conn, centre())
    assert made == {"loops": 1, "stations": 2, "meters": 1, "kits": 0}
    for wrong, reason in (
        (lambda conn: add_first_place(conn, centre()), "has a first centre"),
        (lambda conn: equip(conn, centre(site_code="OTHER")), "no such site"),
        (
            lambda conn: equip(conn, centre(kits=[{"code": "K", "items": {"X": 1}}])),
            "Add these items",
        ),
        (
            lambda conn: equip(
                conn, centre(meters=[{"name": "SCALE", "kind": "kg", "unit": "kg"},
                                     {"name": "bay 1", "kind": "kg", "unit": "kg"}],
                             loops=[{**CENTRE["loops"][0],
                                     "stations": ["Electricity meter"]}])
            ),
            "is a meter already",
        ),
    ):  # fmt: skip
        try:
            with owner.begin() as conn:
                wrong(conn)
        except NotPossible as error:
            assert reason in str(error), error
        else:
            raise AssertionError(f"Accepted what has to fail with: {reason}")

    # More is added. What was there stays, also after a repeated command.
    kits = [{"code": "STANDARD", "items": {"TUBING": 1}}]
    with owner.begin() as conn:
        admin: UUID = conn.scalar(
            text("SELECT principal_id FROM assignment ORDER BY starts_at, id LIMIT 1")
        )
        conn.execute(
            text("""INSERT INTO stock_item (operator_id, site_id, entity_id, id, code,
                        base_unit, actor_id)
                    VALUES (:o, :s, :e, :i, 'TUBING', 'each', :a)"""),
            dict(o=operator, s=site, e=entity, i=uuid4(), a=admin),
        )
        loop = {**CENTRE["loops"][0], "stations": ["Bay 1", "Bay 2", "Bay 3"]}
        grown = centre(loops=[loop], kits=kits)
        assert equip(conn, grown) == dict(loops=0, stations=1, meters=0, kits=1)
        assert equip(conn, grown) == dict(loops=0, stations=0, meters=0, kits=0)
        kits[0]["items"] = {"TUBING": 2}
        assert equip(conn, centre(loops=[loop], kits=kits))["kits"] == 1
        revisions = conn.scalar(text("SELECT max(revision) FROM kit_recipe"))
        assert revisions == 2

    # The login of the service sees its centre through the rules of each row only.
    url = owner.url.set(username="di_care_app", password=second["di_care_app"])
    service = create_engine(url)
    access = Access(service, ISSUER, (), FixedRoles(), from_database=True)
    (binding,) = access.held(people[0])
    names = read_names(access, people[0], binding)
    assert [a.name for a in names.assets if a.kind == "station"] == [
        "Bay 1", "Bay 2", "Bay 3",
    ]  # fmt: skip
    with service.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM asset_name")) == 0
        assert not conn.scalar(text("SELECT has_schema_privilege('public', 'CREATE')"))
        # Nobody released the loop, so nobody can start on it.
    with owner.connect() as conn:
        assert conn.scalar(text("SELECT status FROM centre_loop")) == "unknown"
    # The weekly job finds a place once it has a manager, and makes one report.
    jobs = create_engine(
        owner.url.set(username="di_care_jobs", password=second["di_care_jobs"])
    )
    worker = Access(jobs, ISSUER, (), FixedRoles(), from_database=True)
    assert make_due(worker) == (0, 0)
    with owner.begin() as conn:
        boss = {"o": operator, "s": site, "e": entity, "p": uuid4(), "i": ISSUER}
        conn.execute(
            text("""INSERT INTO principal (operator_id, id, issuer, subject)
                    VALUES (:o, :p, :i, 'boss')"""),
            boss,
        )
        conn.execute(
            text("""INSERT INTO assignment VALUES (:o, gen_random_uuid(), :p, :s, :e,
                        'manager', 'v1', now(), now() + interval '1 day')"""),
            boss,
        )
    assert make_due(worker) == (1, 0)
    assert make_due(worker) == (0, 0)
    with service.connect() as conn:
        assert not conn.scalar(
            text("""SELECT has_function_privilege('public.weekly_managers(text)',
                        'EXECUTE')""")
        )
    jobs.dispose()
    service.dispose()
    assert Path("db/grants/usage.sql").exists()
    print("Set up a first centre from the published commands, and repeated them.")
