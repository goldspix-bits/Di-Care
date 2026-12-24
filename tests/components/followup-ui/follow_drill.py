"""One missed session with a new date, for the browser suite.

Avery is in the care team and Blair is the manager. The steps are checked
afterwards without the application.
"""

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine

ENTITY = UUID(int=2_930)
GRANTS = """
    GRANT SELECT, INSERT ON public.incident, public.incident_booking, public.follow_up
        TO {role};
    GRANT EXECUTE ON FUNCTION public.holds_relation(text) TO {role}
"""


class FollowDrill:
    def __init__(self, admin: Engine, role: str, shift: Any, day: date) -> None:
        self.admin, self.role, self.shift, self.day = admin, role, shift, day
        self.owner = (shift["A"], shift["SITE"], ENTITY)
        self.people = (
            (shift["AVERY"], "capture", UUID(int=2_931)),
            (shift["BLAIR"], "manager", UUID(int=2_932)),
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
            run(GRANTS.format(role=self.role))
            run("INSERT INTO billing_entity VALUES (%s,%s,'third')", (a, x))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (a, site, x))
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (a, grant, person, site, x, role),
                )
        later = self.day + timedelta(days=1)
        rows = (
            ("LOST-1", self.day, "SYN-F1"),
            ("NEXT-1", later, "SYN-F1"),
            ("NEXT-2", later, "SYN-F2"),
        )
        return {
            "entity": str(x),
            "day": str(self.day),
            "next": str(later),
            "late": self.shift["HEADER"]
            + f"LATE-3,{site},{self.day},AM,SYN-F3,HD,PAYER\n",
            "roster": self.shift["HEADER"]
            + "".join(f"{b},{site},{d},AM,{p},HD,PAYER\n" for b, d, p in rows),
        }

    def verify(self) -> dict[str, Any]:
        """Three steps by the right people, on the original booking."""
        with self.admin.connect() as conn:
            found = [
                tuple(row)
                for row in conn.exec_driver_sql(
                    """SELECT f.revision, f.state, f.actor_id, s.state
                       FROM follow_up f
                       JOIN incident_booking b
                         ON (b.operator_id, b.id) = (f.operator_id, f.link_id)
                       JOIN care_session s
                         ON (s.operator_id, s.booking_id) = (b.operator_id, b.booking_id)
                       WHERE f.entity_id = %s ORDER BY f.revision""",
                    (ENTITY,),
                ).all()
            ]
            (sessions, linked) = conn.exec_driver_sql(
                """SELECT count(*), count(d.verdict) FILTER (WHERE d.verdict = 'same')
                   FROM walk_in w
                   LEFT JOIN booking_match m ON m.session_id = w.session_id
                   LEFT JOIN match_decision d ON d.booking_id = m.booking_id
                   WHERE w.entity_id = %s""",
                (ENTITY,),
            ).one()
            late: int = conn.exec_driver_sql(
                """SELECT count(*) FROM care_session s JOIN external_booking b
                     ON b.booking_id = s.booking_id
                   WHERE b.entity_id = %s AND b.source_booking_id = 'LATE-3'""",
                (ENTITY,),
            ).scalar_one()
        assert (sessions, linked, late) == (1, 1, 0)
        (nurse, _, _), (manager, _, _) = self.people
        assert found == [
            (1, "open", nurse, "missed"),
            (2, "proposed", manager, "missed"),
            (3, "rebooked", nurse, "missed"),
        ], found
        return {"steps": len(found)}
