"""A billing person and an approver at a place of their own, for the browser suite."""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

PLACE = UUID(int=28)


class MoneyDrill:
    def __init__(self, admin: Engine, shift: Any) -> None:
        self.admin = admin
        self.place = (shift["A"], shift["SITE"], PLACE)
        self.people = (
            (shift["AVERY"], "approver", UUID(int=2_901)),
            (shift["BLAIR"], "billing", UUID(int=2_902)),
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
            for person, role, grant in self.people
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        operator, site, entity = self.place
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run("INSERT INTO billing_entity VALUES (%s,%s,'money')", (operator, entity))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", self.place)
            for person, relation, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, relation),
                )
        return {"entity": str(entity)}

    def verify(self) -> dict[str, Any]:
        """One rate and one approved bill, each by two people, with a sealed photo."""
        avery, blair = self.people[0][0], self.people[1][0]
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (PLACE,))]

            assert rows(
                """SELECT service_code, amount_minor FROM service_rate
                   WHERE entity_id = %s"""
            ) == [("HD-FIRST", 300_050)]
            assert rows(
                """SELECT c.actor_id, d.actor_id FROM rate_change c
                   JOIN rate_decision d ON d.change_id = c.id WHERE c.entity_id = %s"""
            ) == [(blair, avery)]
            assert rows(
                """SELECT e.source_ref, e.state, e.amount_minor, x.supplier, f.media_type
                   FROM expense e JOIN expense_detail x ON x.expense_id = e.id
                   JOIN evidence_file f ON f.id = x.evidence_id WHERE e.entity_id = %s"""
            ) == [
                ("REC-UI-1", "approved", 125_000, "Synthetic Service Co", "image/jpeg")
            ]
            assert rows(
                "SELECT count(*)::int FROM export_line WHERE entity_id = %s"
            ) == [(1,)]
        return {"verified": True}
