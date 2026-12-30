"""One loop with one booking, for the browser journey from a bad reading to a release.

Blair is the nurse. Avery releases, and is the one with a second factor.
"""

from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.patients.keys import PatientKeys

ENTITY, LOOP, POLICY, METER, STATION = (UUID(int=n) for n in range(2_990, 2_995))


class WaterDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, shift: Any, day: date
    ) -> None:
        self.admin, self.runtime, self.role = admin, runtime, role
        self.shift, self.day = shift, day
        self.owner = (shift["A"], shift["SITE"], ENTITY)
        self.people = (
            (shift["AVERY"], "release", UUID(int=2_995)),
            (shift["BLAIR"], "capture", UUID(int=2_996)),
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
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        a, site, x = self.owner
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run("INSERT INTO billing_entity VALUES (%s,%s,'water')", (a, x))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (a, site, x))
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (a, grant, person, site, x, role),
                )
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                    status,policy_id,released_at,release_until,confirmed_version,
                    confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '4 hours',1,
                    now(),now()+interval '4 hours')""",
                (*self.owner, LOOP, POLICY),
            )
            run(
                """INSERT INTO centre_station
                       (operator_id,site_id,entity_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s,%s)""",
                (*self.owner, STATION, LOOP),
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
        return {"entity": str(x), "meter": str(METER), "loop": str(LOOP)}

    def start(self) -> dict[str, Any]:
        """One patient starts, now that the reading is in order."""
        from app.identity.access import Access, Binding, FixedRoles
        from app.identity.scope import Scope
        from app.sessions.contracts import StartRequest
        from app.sessions.service import commit_roster, read_roster, start_session

        a, site, x = self.owner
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
        roster = f"{self.shift['HEADER']}WAT-1,{site},{self.day},AM,SYN-W1,HD,PAYER\n"
        commit_roster(
            access, nurse.subject, nurse, uuid4(), roster.encode(),
            sha256(roster.encode()).hexdigest(), self.day, datetime.now(UTC),
        )  # fmt: skip
        (session,) = read_roster(
            access, nurse.subject, nurse, self.day, None, None, 10
        ).sessions
        body = StartRequest(
            occurred_at=datetime.now(UTC), station_id=STATION, loop_id=LOOP,
            loop_version=1, patient_confirmed=True,
        )  # fmt: skip
        start_session(
            access, nurse.subject, nurse, uuid4(), session.session_id, session.version, body
        )  # fmt: skip
        return {"started": 1}

    def wait(self) -> dict[str, Any]:
        """As if some minutes passed since the hold, because a release needs that."""
        with self.admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            moved = conn.exec_driver_sql(
                "UPDATE loop_hold SET opened_at=opened_at-interval '3 minutes'"
                " WHERE loop_id=%s",
                (LOOP,),
            )
        return {"moved": moved.rowcount}

    def verify(self) -> dict[str, Any]:
        """One hold, ended by one release of the person who read nothing."""
        with self.admin.connect() as conn:
            rows = conn.exec_driver_sql(
                """SELECT e.actor_id, trim_scale(r.value)::text, r.actor_id
                   FROM loop_hold h
                   JOIN release_evidence e
                     ON (e.operator_id, e.id) = (h.operator_id, h.release_event_id)
                   JOIN release_check c
                     ON (c.operator_id, c.release_id) = (e.operator_id, e.id)
                   JOIN asset_reading r
                     ON (r.operator_id, r.id) = (c.operator_id, c.reading_id)
                   WHERE h.entity_id = %s""",
                (ENTITY,),
            ).all()
        expected = (self.shift["AVERY"], "12", self.shift["BLAIR"])
        assert [tuple(row) for row in rows] == [expected], rows
        return {"released": 1}
