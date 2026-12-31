"""Seal the references of a new operator, change its key, and refuse other keys."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Engine

from app.identity.access import Access, Binding, FixedRoles
from app.identity.scope import Scope
from app.patients.__main__ import new_key, reseal, status
from app.patients.keys import SEALED, PatientKeyError, PatientKeys
from app.roster.service import scoped_preview
from app.sessions.lifecycle import Refused
from app.sessions.service import commit_roster, read_roster

HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"
DAY = date(2026, 9, 14)


def ring(operator: UUID, current: str, lookup: str | None, **keys: str) -> PatientKeys:
    own = {"current": current, "keys": keys, "lookup": lookup}
    return PatientKeys.model_validate({"operators": {operator: own}})


def verify(admin: Engine, runtime: Engine) -> None:
    operator, site, region, person, grant = (uuid4() for _ in range(5))
    first, second, lookup = new_key(), new_key(), new_key()
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        run("INSERT INTO operator VALUES (%s)", (operator,))
        run("INSERT INTO region VALUES (%s,%s,'sealed')", (operator, region))
        run(
            "INSERT INTO site VALUES (%s,%s,%s,'SEALED','UTC')",
            (operator, site, region),
        )
        run(
            "INSERT INTO principal VALUES (%s,%s,'demo',%s)",
            (operator, person, str(person)),
        )
        run(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'capture','v1',
                now()-interval '1 hour',now()+interval '1 day')""",
            (operator, grant, person, site),
        )
    nurse = Binding(
        subject=str(person), role="capture",
        scope=Scope(operator, person, site, None, grant),
    )  # fmt: skip
    sealed = Access(
        runtime, "demo", (nurse,), FixedRoles(),
        patients=ring(operator, "one", lookup, one=first),
    )  # fmt: skip

    def commit(access: Access, *bookings: tuple[str, str]) -> bool:
        content = file(*bookings)
        return commit_roster(
            access, nurse.subject, nurse, uuid4(), content,
            sha256(content).hexdigest(), DAY, datetime.now(UTC),
        ).created  # fmt: skip

    def file(*bookings: tuple[str, str]) -> bytes:
        rows = (f"{name},SEALED,{DAY},AM,{who},HD,PAYER\n" for name, who in bookings)
        return (HEADER + "".join(rows)).encode()

    def patients(access: Access) -> dict[str, tuple[str, UUID]]:
        page = read_roster(access, nurse.subject, nurse, DAY)
        return {
            s.source_booking_id: (s.patient_ref, s.patient_id) for s in page.sessions
        }

    def stored() -> list[Any]:
        with admin.connect() as conn:
            return list(
                conn.exec_driver_sql(
                    """SELECT payload ->> 'patient_ref' FROM import_row
                       WHERE operator_id = %s ORDER BY batch_id, line""",
                    (operator,),
                ).scalars()
            )

    def tables() -> dict[str, int]:
        """How many rows the operator has in each table that a roster writes."""
        names = ("import_batch", "import_row", "external_booking", "care_session",
                 "observation", "command_receipt", "event_audit", "event_outbox")  # fmt: skip
        with admin.connect() as conn:
            return {
                name: conn.exec_driver_sql(
                    f"SELECT count(*) FROM {name} WHERE operator_id = %s", (operator,)
                ).scalar_one()
                for name in names
            }

    def fails(kind: type[BaseException], call: Callable[[], object]) -> BaseException:
        try:
            call()
        except kind as error:
            return error
        raise AssertionError(f"Expected {kind.__name__}")

    commit(sealed, ("SEAL-1", "MRN-771"), ("SEAL-2", "MRN-772"))
    commit(sealed, ("SEAL-3", "MRN-771"))
    seen = patients(sealed)
    assert [seen[f"SEAL-{n}"][0] for n in (1, 2, 3)] == [
        "MRN-771",
        "MRN-772",
        "MRN-771",
    ]
    assert seen["SEAL-1"][1] == seen["SEAL-3"][1] != seen["SEAL-2"][1]
    assert seen["SEAL-1"][1] != uuid5(operator, "patient:MRN-771")
    # The database holds neither a reference nor anything that is computed from it alone.
    assert len(stored()) == 3 and all(v.startswith(SEALED + "one:") for v in stored())
    plain = {
        booking.fingerprint
        for booking in scoped_preview(
            replace(sealed, patients=PatientKeys(synthetic=True)), nurse.subject, nurse,
            file(("NEW", "MRN-771")), None,
        ).preview.accepted
    }  # fmt: skip
    with admin.connect() as conn:
        dump = "\n".join(
            str(row)
            for table in (
                "import_row", "external_booking", "care_session", "observation",
                "event_outbox", "command_receipt", "event_audit", "read_audit",
            )
            for row in conn.exec_driver_sql(
                f"SELECT to_jsonb(t) FROM {table} t WHERE operator_id = %s", (operator,)
            )
        )  # fmt: skip
    assert "SEAL-1" in dump and "MRN-77" not in dump
    assert not any(mark in dump for mark in plain)
    # A repeated booking is still recognised, and a changed one refused.
    again = scoped_preview(
        sealed, nurse.subject, nurse,
        file(("SEAL-1", "MRN-771"), ("SEAL-2", "MRN-9")), None,
    ).preview  # fmt: skip
    assert (
        again.duplicates == (2,) and again.rejected[0].code == "conflicting_duplicate"
    )

    # Without the keys, or with others, nothing is shown and nothing is added.
    bare = replace(sealed, patients=PatientKeys())
    fails(PatientKeyError, lambda: patients(bare))
    before = tables()
    fails(PatientKeyError, lambda: commit(bare, ("SEAL-4", "MRN-773")))
    assert tables() == before
    for lost in (None, new_key()):
        other = replace(sealed, patients=ring(operator, "one", lost, one=first))
        error = fails(Refused, lambda: commit(other, ("SEAL-4", "MRN-773")))
        assert isinstance(error, Refused) and error.code == "patient_key_changed"
    assert len(stored()) == 3

    # A second key seals new rows. The old rows move to it, and then need no other.
    both = ring(operator, "two", lookup, one=first, two=second)
    changed = replace(sealed, patients=both)
    commit(changed, ("SEAL-4", "MRN-771"))
    assert patients(changed)["SEAL-4"] == seen["SEAL-1"]
    fails(SystemExit, lambda: reseal(runtime, both, operator))
    assert status(admin, operator) == {("reference", "one"): 3, ("reference", "two"): 1}
    assert (reseal(admin, both, operator), reseal(admin, both, operator)) == (
        (3, 0), (0, 0),
    )  # fmt: skip
    assert status(admin, operator) == {("reference", "two"): 4}
    alone = replace(sealed, patients=ring(operator, "two", lookup, two=second))
    assert patients(alone) == seen | {"SEAL-4": seen["SEAL-1"]}

    # A row that takes the place of another does not open.
    with admin.begin() as conn:
        conn.exec_driver_sql(
            """UPDATE import_row SET payload = jsonb_set(payload, '{patient_ref}',
                   (SELECT to_jsonb(max(payload ->> 'patient_ref')) FROM import_row
                    WHERE operator_id = %(op)s))
               WHERE operator_id = %(op)s""",
            {"op": operator},
        )
    fails(PatientKeyError, lambda: patients(alone))
    print("Verified sealed patient references, a changed key and refused keys.")
