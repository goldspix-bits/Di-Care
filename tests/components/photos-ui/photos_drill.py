"""A nurse with a phone and one running session, for the browser suite."""

from base64 import b64encode
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.assist.gateway import dot, hide

PLACE = UUID(int=2_905)
METER = UUID(int=3_960)


class PhotosDrill:
    def __init__(self, admin: Engine, shift: Any, day: date) -> None:
        self.admin, self.shift, self.day = admin, shift, day
        self.owner = (shift["A"], shift["SITE"], PLACE)
        self.people = (
            (shift["AVERY"], "capture", UUID(int=2_906)),
            (shift["BLAIR"], "manager", UUID(int=2_907)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        operator, site, entity = map(str, self.owner)
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=operator, site_id=site, entity_id=entity,
                           principal_id=str(person), assignment_id=str(grant)),
            )
            for person, role, grant in self.people
        ]  # fmt: skip

    def cameras(self) -> list[dict[str, Any]]:
        operator, site, entity = map(str, self.owner)
        return [
            dict(name="ro-1", operator_id=operator, site_id=site, entity_id=entity,
                 meter_id=str(METER))
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        operator, site, entity = self.owner
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'photos')", (operator, entity)
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", self.owner)
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, role),
                )

            run(
                """INSERT INTO asset_meter (operator_id,site_id,entity_id,id,asset_id,
                       asset_kind,kind,unit,revision,cumulative)
                   VALUES (%s,%s,%s,%s,%s,'meter','tds','ppm',1,false)""",
                (*self.owner, METER, uuid4()),
            )
            # What a person wrote down a moment ago.
            run("SET LOCAL session_replication_role = replica")
            run(
                """INSERT INTO asset_reading (operator_id,site_id,entity_id,id,meter_id,
                       value,unit,captured_at,actor_id)
                   VALUES (%s,%s,%s,%s,%s,42.5,'ppm',now(),%s)""",
                (*self.owner, uuid4(), METER, self.people[0][0]),
            )

        display = {"value": {"value": "42.5", "confidence": 0.97}, "unit": "ppm"}

        def picture(serial: str, confidence: float) -> str:
            value = {"serial": {"value": serial, "confidence": confidence}}
            return b64encode(hide(dot(), "label", value)).decode()

        return {
            "entity": str(entity),
            "nurse": str(self.people[0][0]),
            "labels": [picture(f"SYN-PHOTO-{n}", 0.6) for n in range(6)],
            "display": b64encode(hide(dot(), "meter", display)).decode(),
            "roster": self.shift["HEADER"]
            + f"PHOTO-1,{site},{self.day},AM,SYN-P1,HD,PAYER\n",
        }

    def start(self) -> dict[str, Any]:
        """The session runs. How it starts is shown in the shift journey."""
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")
            session: Any = run(
                """UPDATE care_session SET state='started', station_id=%s,
                       loop_version=1 WHERE entity_id=%s RETURNING id""",
                (self.shift["STATION"], PLACE),
            ).scalar_one()
            run(
                """INSERT INTO session_event (operator_id,site_id,entity_id,session_id,
                       ordinal,kind,event_id,observed_at,actor_id)
                   VALUES (%s,%s,%s,%s,2,'started',%s,now(),%s)""",
                (*self.owner, session, uuid4(), self.people[0][0]),
            )
        return {"started": True}

    def verify(self) -> dict[str, Any]:
        """Five photos were read, one was corrected, and no use was recorded."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (PLACE,))]

            assert rows(
                """SELECT outcome, count(*)::int FROM bot_message WHERE entity_id = %s
                   GROUP BY outcome ORDER BY outcome"""
            ) == [("admitted", 5), ("over_limit", 1), ("unknown_sender", 1)]
            assert rows(
                "SELECT count(*)::int FROM extraction WHERE entity_id = %s"
            ) == [(5,)]
            assert rows(
                """SELECT r.decision, r.fields->>'serial', s.state
                   FROM extraction_review r JOIN care_session s ON s.id = r.session_id
                   WHERE r.entity_id = %s"""
            ) == [("corrected", "SYN-PHOTO-X", "started")]
            assert rows(
                "SELECT count(*)::int FROM serial_use WHERE entity_id = %s"
            ) == [(0,)]
            # The camera was compared. It wrote no reading.
            assert rows(
                "SELECT outcome, value::float FROM camera_image WHERE entity_id = %s"
            ) == [("read", 42.5)]
            assert rows(
                "SELECT count(*)::int FROM asset_reading WHERE entity_id = %s"
            ) == [(1,)]
        return {"verified": True}
