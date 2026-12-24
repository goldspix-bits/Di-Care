"""Names of one place, for the people of that place only."""

from uuid import UUID

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.names.service import read_names
from tools.ci.services.identity import AVERY, BLAIR, PRIMARY

OPERATOR = PRIMARY.operator_id
HERE, THERE = UUID(int=144_001), UUID(int=144_002)


def verify(admin: Engine, runtime: Engine) -> None:
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("""GRANT SELECT ON public.asset_name TO scope_reader;
               GRANT EXECUTE ON FUNCTION public.colleagues() TO scope_reader""")
        region = run(
            "SELECT region_id FROM site WHERE operator_id = %s AND id = %s",
            (OPERATOR, PRIMARY.site_id),
        ).one()[0]
        for place in (HERE, THERE):
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'UTC')",
                (OPERATOR, place, region, f"NAMES-{place.int % 10}"),
            )
        for n, (person, place, role, until) in enumerate(
            (
                (AVERY, HERE, "capture", "1 day"),
                (BLAIR, HERE, "manager", "1 day"),
                (BLAIR, THERE, "manager", "1 day"),
            )
        ):
            grant = UUID(int=144_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,%s,'v1',
                    now()-interval '1 hour',now()+%s::interval)""",
                (OPERATOR, grant, person, place, role, until),
            )
            people[person, place] = Binding(
                subject=str(person), role=role,
                scope=Scope(OPERATOR, person, place, None, grant),
            )  # fmt: skip
        run(
            """UPDATE principal SET display_name = 'Avery Demo'
               WHERE operator_id = %s AND id = %s""",
            (OPERATOR, AVERY),
        )
        for place, name in ((HERE, "Station 1"), (THERE, "Station of others")):
            run(
                """INSERT INTO asset_name (operator_id,site_id,asset_id,kind,name)
                   VALUES (%s,%s,%s,'station',%s)""",
                (OPERATOR, place, UUID(int=144_010), name),
            )
    access = Access(runtime, "demo", tuple(people.values()), FixedRoles())
    here = people[BLAIR, HERE]
    seen = read_names(access, here.subject, here)
    # Blair has no name, so only the number of Blair is known.
    assert [(p.person_id, p.name, p.role) for p in seen.people] == [
        (AVERY, "Avery Demo", "capture")
    ]
    assert [(a.kind, a.name) for a in seen.assets] == [("station", "Station 1")]
    there = people[BLAIR, THERE]
    seen = read_names(access, there.subject, there)
    assert not seen.people and [a.name for a in seen.assets] == ["Station of others"]
    # Whoever left is no colleague any more.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE assignment SET revoked_at = now() WHERE id = %s",
            (people[AVERY, HERE].scope.assignment_id,),
        )
    assert not read_names(access, here.subject, here).people
    # Without a chosen place, the function gives nobody.
    with runtime.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM colleagues()").scalar() == 0
    print("Verified names that only the people of a place see.")
