"""One new item and one labelled delivery, for the browser suite.

Avery works in the warehouse of an entity of its own. Blair gives care there and only
scans. The rows are checked afterwards without the application.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

STORE_Z = UUID(int=21)
GRANTS = """
    GRANT SELECT, INSERT ON stock_item, unit_conversion, goods_receipt, receipt_line,
        stock_lot, lot_receipt, serial_unit TO {role}
"""


class ReceivingDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.place = (shift["A"], shift["SITE"], STORE_Z)
        self.people = (
            (shift["AVERY"], "warehouse", "warehouse", UUID(int=2_970)),
            (shift["BLAIR"], "capture", "member", UUID(int=2_971)),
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
            run(GRANTS.format(role=self.role))
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'arrivals')",
                (operator, entity),
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", self.place)
            for person, _, relation, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, relation),
                )
        return {"entity": str(entity)}

    def verify(self) -> dict[str, Any]:
        """One delivery, although it was sent twice, and one label for each unit."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (STORE_Z,)).all()]

            assert rows(
                "SELECT source, external_ref FROM goods_receipt WHERE entity_id = %s"
            ) == [("Supplier A", "DN-1")]
            moved = rows(
                """SELECT l.lot_code, m.kind, trim_scale(m.qty_signed)::text
                   FROM stock_movement m JOIN stock_lot l
                     ON (l.operator_id, l.id) = (m.operator_id, m.lot_id)
                   WHERE m.entity_id = %s ORDER BY l.lot_code"""
            )
            assert moved == [("LOT-A", "receipt", "2"), ("LOT-B", "receipt", "24")]
            labels = rows(
                """SELECT serial, max_uses, owner, actor_id FROM serial_unit
                   WHERE entity_id = %s ORDER BY serial"""
            )
            avery = self.people[0][0]
            assert labels == [
                ("NEW-1", 1, "OPERATOR", avery), ("NEW-2", 1, "OPERATOR", avery),
            ], labels  # fmt: skip
        return {"labels": len(labels)}
