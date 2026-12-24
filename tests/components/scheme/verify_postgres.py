"""Take files of a scheme once, log the bad ones, and show them to one entity only."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from app.finance.scheme.files import COLUMNS
from app.finance.scheme.policy import SchemeIntake
from app.finance.scheme.service import read_files, read_rows, take_file
from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.sessions.lifecycle import Refused
from tools.ci.services.identity import BLAIR, PRIMARY

OTHER = UUID(int=140_001)
ROW = (
    "PM-JAY,KA,HOSP-1,2026-11-01,2026-11-30,{0},2026-11-03,HD-01,"
    "1500.50,INR,{1},2026-12-02T10:00:00+05:30"
)


def sheet(*rows: str) -> bytes:
    return "\n".join((",".join(COLUMNS), *rows)).encode()


GOOD = sheet(ROW.format("CLM-1", "Paid"), ROW.format("CLM-2", "Under process"))


def refused(code: str, call: Callable[[], object]) -> None:
    try:
        call()
    except Refused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"Expected {code}")


def seed(admin: Engine) -> dict[str, Binding]:
    operator, site, entity = PRIMARY.operator_id, PRIMARY.site_id, PRIMARY.entity_id
    people = {}
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run(
            "GRANT SELECT, INSERT ON public.scheme_import, public.scheme_row"
            " TO scope_reader"
        )
        run("INSERT INTO billing_entity VALUES (%s,%s,'scheme')", (operator, OTHER))
        run("INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, site, OTHER))
        for n, (name, person, place) in enumerate(
            (
                ("officer", PRIMARY.principal_id, entity),
                ("clerk", BLAIR, entity),
                ("elsewhere", PRIMARY.principal_id, OTHER),
            )
        ):
            grant = UUID(int=140_060 + n)
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'billing','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (operator, grant, person, site, place),
            )
            people[name] = Binding(
                subject=str(person), role="billing",
                scope=Scope(operator, person, site, place, grant),
            )  # fmt: skip
    return people


def verify(admin: Engine, runtime: Engine) -> None:
    people = seed(admin)
    officer, elsewhere = people["officer"], people["elsewhere"]
    access = Access(runtime, "demo", tuple(people.values()), FixedRoles())
    entity = PRIMARY.entity_id
    assert entity
    intake = SchemeIntake(
        operator_id=PRIMARY.operator_id, site_id=PRIMARY.site_id, entity_id=entity,
        source="portal", scheme="PM-JAY", state="KA", entity_ref="HOSP-1",
        officers=(PRIMARY.principal_id,),
    )  # fmt: skip

    def take(content: bytes | None, by: Binding = officer, **more: Any) -> Any:
        key = more.get("key") or uuid4()
        at = more.get("at") or datetime.now(UTC)
        return take_file(access, by.subject, by, key, at, content, intake)

    # The same file at the same moment, and once more later: one dataset.
    with ThreadPoolExecutor(4) as pool:
        done = [r.result.file for r in pool.map(take, [GOOD] * 5)]
    first = next(f for f in done if f.outcome == "imported")
    assert sorted(f.outcome for f in done) == ["duplicate"] * 4 + ["imported"]
    assert {f.dataset_id for f in done if f != first} == {first.import_id}
    assert (first.row_count, str(first.period_to)) == (2, "2026-11-30")

    # A lost answer gives the first receipt again.
    key, at = uuid4(), datetime.now(UTC)
    wrong = sheet(ROW.format("CLM-1", "Paid").replace("HOSP-1", "HOSP-2"))
    bad = take(wrong, key=key, at=at)
    again = take(wrong, key=key, at=at)
    assert (bad.created, again.created) == (True, False)
    assert bad.result == again.result
    file = bad.result.file
    assert (file.outcome, file.reason, file.line) == ("rejected", "wrong_entity", 2)
    refused("command_conflict", lambda: take(GOOD, key=key, at=at))
    assert take(None).result.file.reason == "too_large"
    # A bad file may be sent again, and is logged again.
    assert take(wrong).result.file.outcome == "rejected"

    log = read_files(access, officer.subject, officer, intake)
    assert [f.outcome for f in log.files].count("rejected") == 3
    assert len(log.files) == 8
    copy = next(f for f in log.files if f.outcome == "duplicate")
    for one in (first.import_id, copy.import_id):
        rows = read_rows(access, officer.subject, officer, one, intake).rows
        assert [(r.claim_ref, r.official_status) for r in rows] == [
            ("CLM-1", "Paid"),
            ("CLM-2", "Under process"),
        ]
    assert not read_rows(access, officer.subject, officer, file.import_id, intake).rows
    refused(
        "not_found",
        lambda: read_rows(access, officer.subject, officer, uuid4(), intake),
    )

    # A colleague who is not named, and the same person for another entity.
    def others(by: Binding) -> None:
        refused("not_a_scheme_officer", lambda: take(GOOD, by))
        refused(
            "not_a_scheme_officer",
            lambda: read_files(access, by.subject, by, intake),
        )

    others(people["clerk"])
    others(elsewhere)
    refused(
        "not_a_scheme_officer",
        lambda: read_files(access, officer.subject, officer, None),
    )
    # The database keeps the entities apart too, also when the settings are wrong.
    moved = intake.model_copy(update={"entity_id": OTHER})
    assert not read_files(access, elsewhere.subject, elsewhere, moved).files
    refused(
        "not_found",
        lambda: read_rows(access, elsewhere.subject, elsewhere, first.import_id, moved),
    )

    for engine, statement in (
        (runtime, "UPDATE scheme_row SET official_status = 'Rejected'"),
        (runtime, "DELETE FROM scheme_import"),
        (admin, "UPDATE scheme_row SET official_status = 'Rejected'"),
        (admin, "DELETE FROM scheme_import"),
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except DBAPIError:
            continue
        raise AssertionError(f"Expected a refusal: {statement}")
    # Nothing links these rows to a session, the stock or a bill.
    with admin.connect() as conn:
        linked: Any = conn.exec_driver_sql(
            """SELECT DISTINCT confrelid::regclass::text FROM pg_constraint
               WHERE contype = 'f' AND conrelid IN
                 ('scheme_import'::regclass, 'scheme_row'::regclass) ORDER BY 1"""
        ).scalars()
        assert list(linked) == [
            "observation", "principal", "scheme_import", "site_entity",
        ]  # fmt: skip
    print("Verified one dataset for each scheme file, for one entity and its officer.")
