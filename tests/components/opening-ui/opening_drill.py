"""The first stock of a new centre, for the browser suite.

Blair counts in the warehouse of an entity of its own. Avery leads that centre and has
the second factor. The rows are checked afterwards without the application.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

PLACE, ITEM, UNIT = UUID(int=25), UUID(int=3_960), UUID(int=3_961)
GRANTS = """
    GRANT SELECT, INSERT ON stock_item, unit_conversion, goods_receipt, receipt_line,
        stock_lot, lot_receipt, serial_unit, opening_count, opening_signature,
        label_reprint, supplier_return, stock_movement TO {role};
    GRANT UPDATE (state, version) ON serial_unit TO {role};
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO {role}
"""


class OpeningDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.place = (shift["A"], shift["SITE"], PLACE)
        self.people = (
            (shift["AVERY"], "manager", UUID(int=2_990)),
            (shift["BLAIR"], "warehouse", UUID(int=2_991)),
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
        blair = self.people[1][0]
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'opening')",
                (operator, entity),
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", self.place)
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, role),
                )
            run(
                """INSERT INTO stock_item (operator_id, site_id, entity_id, id, code,
                    base_unit, actor_id) VALUES (%s,%s,%s,%s,'DZ-FIRST','each',%s)""",
                (*self.place, ITEM, blair),
            )
            run(
                """INSERT INTO unit_conversion (operator_id, site_id, entity_key, id,
                    item_id, revision, from_unit, factor, actor_id)
                   VALUES (%s,%s,%s,%s,%s,1,'each',1,%s)""",
                (operator, site, str(entity), UNIT, ITEM, blair),
            )
        return {"entity": str(entity)}

    def verify(self) -> dict[str, Any]:
        """The returned count left nothing. The signed one is in stock once.
        One label was printed again, and one unit went back."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (PLACE,)).all()]

            avery, blair = (person for person, _, _ in self.people)
            assert rows(
                """SELECT s.verdict, c.actor_id, s.actor_id, g.actor_id
                   FROM opening_count c
                   JOIN opening_signature s ON (s.operator_id, s.count_id)
                        = (c.operator_id, c.id)
                   LEFT JOIN goods_receipt g ON (g.operator_id, g.external_ref)
                        = (c.operator_id, c.id::text)
                   WHERE c.entity_id = %s ORDER BY c.created_at"""
            ) == [("return", blair, avery, None), ("sign", blair, avery, blair)]
            moved = rows(
                """SELECT l.lot_code, m.kind, trim_scale(m.qty_signed)::text
                   FROM stock_movement m JOIN stock_lot l
                     ON (l.operator_id, l.id) = (m.operator_id, m.lot_id)
                   WHERE m.entity_id = %s ORDER BY m.created_at"""
            )
            assert moved == [
                ("LOT-FIRST", "receipt", "2"), ("LOT-FIRST", "return", "-1"),
            ], moved  # fmt: skip
            labels = rows(
                "SELECT serial, state FROM serial_unit WHERE entity_id = %s ORDER BY 1"
            )
            assert labels == [("FIRST-1", "AVAILABLE"), ("FIRST-2", "RETURNED")]
            assert rows(
                """SELECT s.serial, p.reason FROM label_reprint p
                   JOIN serial_unit s ON (s.operator_id, s.id)
                        = (p.operator_id, p.serial_id)
                   WHERE p.entity_id = %s"""
            ) == [("FIRST-1", "torn")]
        return {"labels": len(labels)}
