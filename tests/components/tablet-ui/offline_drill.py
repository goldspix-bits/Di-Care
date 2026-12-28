"""A small centre whose tablets lose their connection, for the browser suite.

Avery manages it and Blair is the nurse. For one step Avery only releases loops. Three of four sessions have started. The
screens do everything else. `verify` reads what the server has in the end.
"""

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine

from app.patients.keys import PatientKeys

ENTITY, LOOP, POLICY, METER = (UUID(int=n) for n in (2_970, 2_971, 2_972, 2_973))


class OfflineDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, store: str, password: str,
        shift: Any, day: date,
    ) -> None:  # fmt: skip
        self.admin, self.runtime, self.role, self.shift = admin, runtime, role, shift
        self.store = admin.url.set(username=store, password=password)
        self.day = day
        self.owner = (shift["A"], shift["SITE"], ENTITY)
        self.people = (
            (shift["AVERY"], "manager", UUID(int=2_974)),
            (shift["BLAIR"], "capture", UUID(int=2_975)),
            (shift["KEEPER"], "warehouse", UUID(int=2_976)),
            (shift["AVERY"], "release", UUID(int=2_977)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        a, site, x = map(str, self.owner)
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=a, site_id=site, entity_id=x,
                           principal_id=str(person), assignment_id=str(grant)),
            )
            for person, role, grant in self.people
            if role != "warehouse"
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        from app.centre.readings.contracts import ReadingRequest
        from app.centre.readings.service import record_reading
        from app.identity.access import Access, Binding, FixedRoles
        from app.identity.scope import Scope
        from app.sessions.contracts import StartRequest
        from app.sessions.service import commit_roster, start_session

        a, site, x = self.owner
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run("INSERT INTO billing_entity VALUES (%s,%s,'fifth')", (a, x))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (a, site, x))
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (a, grant, person, site, x, role),
                )
            run(
                "UPDATE assignment SET expires_at=now() WHERE id=%s",
                (self.people[3][2],),
            )
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                    status,policy_id,released_at,release_until,confirmed_version,
                    confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '4 hours',1,
                    now(),now()+interval '4 hours')""",
                (*self.owner, LOOP, POLICY),
            )
            for n in (1, 2, 3):
                run(
                    """INSERT INTO centre_station
                           (operator_id,site_id,entity_id,station_id,loop_id)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (*self.owner, UUID(int=2_980 + n), LOOP),
                )
            run(
                """INSERT INTO asset_meter VALUES (%s,%s,%s,DEFAULT,%s,%s,'loop',%s,
                       'tds','ppm',1,false)""",
                (*self.owner, METER, LOOP, LOOP),
            )
            run(
                "INSERT INTO loop_policy VALUES (%s,%s,%s,DEFAULT,%s,%s,1,60)",
                (*self.owner, POLICY, LOOP),
            )
            run(
                """INSERT INTO loop_check VALUES (%s,%s,%s,DEFAULT,%s,1,'tds','ppm',
                       50,30)""",
                (*self.owner, LOOP),
            )

        person, role, grant = self.people[1]
        nurse = Binding(
            subject=str(person), role=role, scope=Scope(a, person, site, x, grant)
        )
        access = Access(
            self.runtime,
            self.shift["ISSUER"],
            (nurse,),
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        )
        rows = "".join(
            f"OFF-{n},{site},{self.day},AM,SYN-O{n},HD,PAYER\n" for n in (1, 2, 3, 4)
        )
        roster = (self.shift["HEADER"] + rows).encode()
        commit_roster(
            access, nurse.subject, nurse, uuid4(), roster,
            sha256(roster).hexdigest(), self.day, datetime.now(UTC),
        )  # fmt: skip
        with self.admin.connect() as conn:
            sessions: Any = conn.exec_driver_sql(
                "SELECT id, version FROM care_session WHERE entity_id=%s ORDER BY line",
                (x,),
            ).all()
        reading = ReadingRequest(
            meter_id=METER, value="10", unit="ppm", captured_at=datetime.now(UTC)
        )
        record_reading(access, nurse.subject, nurse, uuid4(), reading)
        for n, (session, version) in enumerate(sessions[:3], 1):
            start = StartRequest(
                occurred_at=datetime.now(UTC),
                station_id=UUID(int=2_980 + n),
                loop_id=LOOP,
                loop_version=1,
                patient_confirmed=True,
            )
            start_session(
                access, nurse.subject, nurse, uuid4(), session, version, start
            )
        self.stock()
        return {"entity": str(x), "meter": str(METER)}

    def swap(self) -> dict[str, Any]:
        """Avery has one of the two roles at a time."""
        with self.admin.begin() as conn:
            for n in (0, 3):
                conn.exec_driver_sql(
                    """UPDATE assignment SET expires_at = CASE WHEN expires_at > now()
                           THEN now() ELSE now() + interval '1 day' END
                       WHERE id = %s""",
                    (self.people[n][2],),
                )
        return {}

    def stock(self) -> None:
        from app.identity.scope import Scope
        from app.stock.catalogue.service import Catalogue

        a, site, x = self.owner
        person, _, grant = self.people[2]
        scope = Scope(a, person, site, x, grant)
        engine = create_engine(self.store)
        catalogue, later = Catalogue(engine), self.day + timedelta(days=90)
        for n, code in enumerate(("OFF-DZ", "OFF-TUBING")):
            item, unit = UUID(int=3_970 + n), UUID(int=3_972 + n)
            catalogue.add_item(scope, item, code, "each")
            catalogue.add_conversion(scope, unit, item, 1, "each", "1")
            catalogue.receive(
                scope, UUID(int=3_974 + n), "supplier", f"GRN-OFF-{n}",
                UUID(int=3_976 + n), item, unit, "10", UUID(int=3_978 + n),
                "LOT-" + code, later, UUID(int=3_980 + n),
            )  # fmt: skip
        catalogue.add_recipe(
            scope, UUID(int=3_982), "OFF-KIT", 1,
            [(UUID(int=3_983), UUID(int=3_971), "1")],
        )  # fmt: skip
        for n in (1, 2):
            catalogue.issue_label(
                scope, UUID(int=3_984 + n), f"SYN-OFF-{n}", "OPERATOR", 2, "WAREHOUSE",
                UUID(int=3_978), UUID(int=3_980),
            )  # fmt: skip
        engine.dispose()

    def verify(self) -> dict[str, Any]:
        """Everything arrived once. Each tablet's event has one final answer."""
        a, _, x = self.owner
        with self.admin.connect() as conn:

            def one(query: str) -> tuple[Any, ...]:
                return tuple(conn.exec_driver_sql(query, (a, x)).one())

            where = "WHERE operator_id=%s AND entity_id=%s"
            return {
                "uses": one(f"SELECT count(*) FROM serial_use {where}")[0],
                "readings": one(f"SELECT count(*) FROM asset_reading {where}")[0],
                "holds": one(f"SELECT count(*) FROM loop_hold {where}")[0],
                "tablets": one(f"SELECT count(*) FROM sync_device {where}")[0],
                "papers": one(f"SELECT count(*) FROM downtime_entry {where}")[0],
                "ended": one(
                    f"SELECT count(*) FROM care_session {where} AND state='completed'"
                )[0],
                "results": [
                    list(row)
                    for row in conn.exec_driver_sql(
                        f"""SELECT body->>'kind', status, reason FROM sync_result
                            {where} ORDER BY received_at""",
                        (a, x),
                    )
                ],
            }
