"""Two administrators and a newcomer, on a server that reads access from the database.

A third administrator, who is only known here, has asked for access for Blair. Avery has
the second factor and approves it. Blair can then sign in there, until Avery ends it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from app.identity.access import Access, FixedRoles
from app.people.contracts import AccessRequest
from app.people.first import name_first
from app.people.service import request_access

PLACE = UUID(int=23)
HELPER = "helper-only-in-this-drill"
GRANTS = """
    GRANT EXECUTE ON FUNCTION public.account_assignments(text, text),
        public.request_access(uuid, text, text, text, text, timestamptz, timestamptz, text),
        public.decide_access(uuid, uuid, text, uuid, text),
        public.end_access(uuid, uuid, text), public.list_access() TO {role};
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO {role}
"""


class PeopleDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, shift: Any, issuer: str
    ) -> None:
        self.admin, self.runtime, self.role = admin, runtime, role
        self.operator, self.site = shift["A"], shift["SITE"]
        self.avery, self.blair = str(shift["AVERY"]), str(shift["BLAIR"])
        self.issuer = issuer

    def prepare(self) -> dict[str, Any]:
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'people')",
                (self.operator, PLACE),
            )
            run(
                "INSERT INTO site_entity VALUES (%s,%s,%s)",
                (self.operator, self.site, PLACE),
            )
        named = [self.avery, HELPER]
        name_first(
            self.admin, self.operator, self.site, PLACE, self.issuer, named, days=30
        )
        access = Access(self.runtime, self.issuer, (), FixedRoles(), from_database=True)
        (helper,) = access.held(HELPER)
        now = datetime.now(UTC)
        request_access(
            access, HELPER, helper, uuid4(),
            AccessRequest(
                requested_at=now, account=self.blair, person_name="Blair Demo",
                role="capture", starts_at=now, expires_at=now + timedelta(days=30),
                reason="new_nurse",
            ),
        )  # fmt: skip
        return {"entity": str(PLACE), "newcomer": self.blair}

    def verify(self) -> dict[str, Any]:
        """One grant by two people, then its end. The other request still waits."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (PLACE,)).all()]

            assert rows(
                """SELECT a.relation, a.revoked_at IS NOT NULL, r.actor_id <> d.actor_id,
                          d.verdict, e.reason
                   FROM assignment a JOIN access_request r USING (operator_id, id)
                   JOIN access_decision d ON d.request_id = a.id
                   JOIN access_end e ON e.assignment_id = a.id
                   WHERE a.entity_id = %s"""
            ) == [("capture", True, True, "approve", "left_the_centre")]
            waiting = rows(
                """SELECT r.person_name, r.relation FROM access_request r
                   WHERE r.entity_id = %s AND NOT EXISTS (SELECT FROM access_decision d
                       WHERE d.request_id = r.id)"""
            )
            assert waiting == [("Casey Demo", "warehouse")], waiting
        return {"waiting": len(waiting)}
