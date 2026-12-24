"""A billing person and an approver at a place of their own, for the browser suite."""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

PLACE = UUID(int=28)


class MoneyDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.place = (shift["A"], shift["SITE"], PLACE)
        self.people = (
            (shift["AVERY"], "approver", UUID(int=2_903)),
            (shift["BLAIR"], "billing", UUID(int=2_904)),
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

    def scheme(self) -> dict[str, Any]:
        """Blair is the named officer for one made-up scheme file."""
        operator, site, entity = (str(value) for value in self.place)
        return dict(
            operator_id=operator, site_id=site, entity_id=entity, source="portal",
            scheme="SCHEME-A", state="KA", entity_ref="HOSP-1",
            officers=[str(self.people[1][0])],
        )  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        operator, site, entity = self.place
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(
                "GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof"
                f" TO {self.role}"
            )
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
            assert rows(
                """SELECT outcome, reason, row_count FROM scheme_import
                   WHERE entity_id = %s ORDER BY created_at"""
            ) == [
                ("rejected", "wrong_entity", None),
                ("imported", None, 1),
                ("duplicate", None, None),
            ]
        return {"verified": True}
