"""What the screens cannot do in the release drill, and the check of what it left.

The browser suite runs this beside the application, on the database of the shift.
Each step uses the service that a route would call. Only the second loop and its
silent writer are entered directly, as the site's owner would.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

LEAD, LEAD_GRANT = UUID(int=2_910), UUID(int=2_911)
OTHER_LOOP, OTHER_STATION = UUID(int=904), UUID(int=905)
TABLET = UUID(int=2_912)
GRANTS = """
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON public.step_up_proof TO {role};
    GRANT EXECUTE ON FUNCTION public.release_loop(uuid, uuid, bigint, integer,
        uuid[], uuid, text) TO {role}
"""


class Drill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, shift: Any, day: date, meter: str
    ) -> None:  # fmt: skip
        from app.identity.access import Access, Binding, FixedRoles
        from app.identity.scope import Scope
        from app.patients.keys import PatientKeys

        self.admin, self.runtime, self.role = admin, runtime, role
        self.day, self.meter, self.header = day, UUID(meter), shift["HEADER"]
        self.owner = (shift["A"], shift["SITE"], shift["X"])
        self.issuer = shift["ISSUER"]
        self.loop, self.station = shift["LOOP"], shift["STATION"]
        a, site, x = self.owner
        self.lead = Binding(
            subject=str(LEAD), role="release", scope=Scope(a, LEAD, site, x, LEAD_GRANT)
        )
        nurse = shift["AVERY"]
        self.nurse = Binding(
            subject=str(nurse),
            role="capture",
            scope=Scope(a, nurse, site, x, shift["GRANT"]),
        )
        self.access = Access(
            runtime,
            self.issuer,
            (self.lead, self.nurse),
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        )

    def prepare(self) -> dict[str, Any]:
        """A second, released loop, a person who may release, and four bookings."""
        a, site, x = self.owner
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run(
                "INSERT INTO principal VALUES (%s,%s,%s,%s)",
                (a, LEAD, self.issuer, str(LEAD)),
            )
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,'release','v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (a, LEAD_GRANT, LEAD, site, x),
            )
            run(
                """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                    status,policy_id,released_at,release_until,confirmed_version,
                    confirmed_at,confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '4 hours',1,
                    now(),now()+interval '4 hours')""",
                (*self.owner, OTHER_LOOP, UUID(int=2_913)),
            )
            run(
                """INSERT INTO centre_station
                       (operator_id,site_id,entity_id,station_id,loop_id)
                   VALUES (%s,%s,%s,%s,%s)""",
                (*self.owner, OTHER_STATION, OTHER_LOOP),
            )
        rows = "".join(
            f"DRILL-{n},{site},{self.day},PM,SYN-D{n},HD,PAYER\n" for n in range(1, 5)
        )
        return {
            "loop": str(self.loop),
            "station": str(self.station),
            "other_loop": str(OTHER_LOOP),
            "other_station": str(OTHER_STATION),
            "day": str(self.day),
            "roster": self.header + rows,
        }

    def high_reading(self) -> dict[str, Any]:
        """A colleague's reading above the limit, while the tablet is offline."""
        from app.centre.readings.contracts import ReadingRequest
        from app.centre.readings.service import record_reading

        body = ReadingRequest.model_validate(
            dict(
                meter_id=self.meter, value="70", unit="ppm",
                captured_at=datetime.now(UTC),
            )
        )  # fmt: skip
        done = record_reading(
            self.access, self.nurse.subject, self.nurse, uuid4(), body
        )
        assert done.result.held
        return {"held": True}

    def release(self) -> dict[str, Any]:
        """The lead releases with a fresh second factor and the current readings."""
        from app.centre.readings.contracts import ReleaseRequest
        from app.centre.readings.service import read_loop, release_loop
        from app.identity.proof import Evidence, issue_proof
        from app.identity.scope import scoped_transaction

        lead = self.lead
        # As if it was read some minutes ago, because a release waits for that.
        with self.admin.begin() as conn:
            conn.exec_driver_sql("SET LOCAL session_replication_role = replica")
            conn.exec_driver_sql(
                "UPDATE loop_hold SET opened_at=opened_at-interval '3 minutes'"
                " WHERE loop_id=%s",
                (self.loop,),
            )
        view = read_loop(self.access, lead.subject, lead, self.loop)
        now = datetime.now(UTC)
        with scoped_transaction(self.runtime, lead.scope) as conn:
            proof = issue_proof(
                conn, lead.scope, "loop.release", f"loop/{self.loop}", Evidence("mfa", now)
            )  # fmt: skip
        body = ReleaseRequest.model_validate(
            dict(
                released_at=now, policy_revision=view.policy_revision,
                readings=[check.reading_id for check in view.checks],
                proof_id=proof.proof_id, reason="lab_check",
            )
        )  # fmt: skip
        done = release_loop(
            self.access, lead.subject, lead, uuid4(), self.loop, view.loop_version, body
        )
        return {"loop_version": done.result.loop_version}

    def silence_writer(self) -> dict[str, Any]:
        """The second loop gets a designated tablet that never reports."""
        with self.admin.begin() as conn:
            conn.exec_driver_sql(
                """INSERT INTO writer_contact
                       (operator_id,site_id,entity_id,loop_id,device_id)
                   VALUES (%s,%s,%s,%s,%s)""",
                (*self.owner, OTHER_LOOP, TABLET),
            )
        return {"designated": True}

    def evidence(self) -> dict[str, Any]:
        """Check the final rows without the application, and name them."""
        with self.admin.connect() as conn:

            def rows(sql: str, *given: Any) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, given).all()]

            sessions = rows(
                """SELECT r.payload->>'source_booking_id', s.state, s.station_id,
                          s.loop_version, s.id
                   FROM care_session s JOIN import_row r
                     ON (r.operator_id, r.batch_id, r.line)
                        = (s.operator_id, s.batch_id, s.line)
                   WHERE r.payload->>'source_booking_id' LIKE 'DRILL-%%' ORDER BY 1"""
            )
            (release,) = rows(
                "SELECT id, version, actor_id, proof_id, valid_until - decided_at"
                " FROM release_evidence"
            )
            assert [row[:4] for row in sessions] == [
                ("DRILL-1", "started", OTHER_STATION, 1),
                ("DRILL-2", "started", self.station, release[1]),
                ("DRILL-3", "draft", None, None),
                ("DRILL-4", "draft", None, None),
            ], sessions
            assert (release[2], release[4]) == (LEAD, timedelta(minutes=60))
            holds = rows(
                "SELECT id, loop_id, release_event_id FROM loop_hold ORDER BY opened_at"
            )
            # The first hold ended with the release. The one after it is still open.
            assert [(row[1], row[2]) for row in holds] == [
                (self.loop, release[0]), (self.loop, None),
            ], holds  # fmt: skip
            readings = rows(
                """SELECT c.reading_id, trim_scale(r.value)::text, r.actor_id
                   FROM release_check c JOIN asset_reading r
                     ON (r.operator_id, r.id) = (c.operator_id, c.reading_id)"""
            )
            assert [row[1:] for row in readings] == [
                ("12", self.nurse.scope.principal_id)
            ]
            events = [release[0], *(hold[0] for hold in holds), readings[0][0]]
            (known,) = rows(
                "SELECT count(DISTINCT event_id) FROM command_receipt WHERE event_id = ANY(%s)",
                events,
            )
            assert known == (len(events),)
        return {
            "First hold": str(holds[0][0]),
            "Reading that supported the release": str(readings[0][0]),
            "Release": str(release[0]),
            "Second factor of the release": str(release[3]),
            "Hold that came while the tablet was offline": str(holds[1][0]),
            "Started on the other loop": str(sessions[0][4]),
            "Started after the release": str(sessions[1][4]),
            "Never started": f"{sessions[2][4]}, {sessions[3][4]}",
        }
