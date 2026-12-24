"""An auditor and a nurse, for the browser suite.

Blair is given the audit role at an entity of its own, where Avery gives care, and
looks up what Avery did there.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

PLACE = UUID(int=22)
GRANT = """
    GRANT EXECUTE ON FUNCTION public.search_audit(timestamptz, timestamptz, uuid, text,
        uuid, boolean, timestamptz, text, bigint, integer) TO {role}
"""


class AuditDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.place = (shift["A"], shift["SITE"], PLACE)
        self.people = (
            (shift["AVERY"], "capture", "member", UUID(int=2_980)),
            (shift["BLAIR"], "auditor", "auditor", UUID(int=2_981)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        operator, site, entity = (str(value) for value in self.place)
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=operator, site_id=site, entity_id=entity,
                           principal_id=str(person), assignment_id=str(grant)),
            )
            for person, role, _, grant in self.people
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        operator, site, entity = self.place
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANT.format(role=self.role))
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'lookup')", (operator, entity)
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", self.place)
            for person, _, relation, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, relation),
                )
        return {"entity": str(entity), "person": str(self.people[0][0])}

    def verify(self) -> dict[str, Any]:
        """The searches themselves were recorded in the auditor's name."""
        with self.admin.connect() as conn:
            found = conn.exec_driver_sql(
                """SELECT DISTINCT actor_id, decision FROM read_audit
                   WHERE entity_id = %s AND operation = 'searchAudit'
                   ORDER BY decision""",
                (PLACE,),
            ).all()
        avery, blair = self.people[0][0], self.people[1][0]
        assert [tuple(row) for row in found] == [(blair, "allowed"), (avery, "denied")]
        return {"searched": True}
