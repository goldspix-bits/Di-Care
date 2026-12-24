"""A depot and a ward of its own, for the browser suite.

Avery works in the depot and manages the ward, where Blair is a nurse. The rows are checked afterwards
without the application.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

DEPOT, WARD = UUID(int=26), UUID(int=27)
GRANTS = """
    GRANT SELECT, INSERT ON stock_item, unit_conversion, goods_receipt, receipt_line,
        stock_lot, lot_receipt, serial_unit, stock_movement, transfer_leg, stock_hold,
        stock_reservation TO {role};
    GRANT UPDATE (state, version) ON serial_unit TO {role};
    GRANT UPDATE (cancel_event_id) ON stock_reservation TO {role};
    GRANT UPDATE (lift_event_id) ON stock_hold TO {role};
    GRANT EXECUTE ON FUNCTION transfer_places() TO {role}
"""


class MovesDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.operator, self.site = shift["A"], shift["SITE"]
        self.people = (
            (shift["AVERY"], DEPOT, "warehouse", "warehouse", UUID(int=2_997)),
            (shift["BLAIR"], WARD, "capture", "capture", UUID(int=2_998)),
            (shift["AVERY"], WARD, "manager", "manager", UUID(int=2_999)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=str(self.operator), site_id=str(self.site),
                           entity_id=str(entity), principal_id=str(person),
                           assignment_id=str(grant)),
            )
            for person, entity, role, _, grant in self.people
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            for entity, name in ((DEPOT, "depot"), (WARD, "ward")):
                run(
                    "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                    (self.operator, entity, name),
                )
                run(
                    "INSERT INTO site_entity VALUES (%s,%s,%s)",
                    (self.operator, self.site, entity),
                )
            for person, entity, _, relation, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (self.operator, grant, person, self.site, entity, relation),
                )
        return {"depot": str(DEPOT), "ward": str(WARD)}

    def verify(self) -> dict[str, Any]:
        """One arrival although it was sent twice, and every unit at one place."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                found = conn.exec_driver_sql(sql, (DEPOT, WARD)).all()
                return [tuple(row) for row in found]

            legs = rows(
                """SELECT kind, entity_id, serials, reason FROM transfer_leg
                   WHERE entity_id IN (%s, %s) ORDER BY created_at"""
            )
            assert legs == [
                ("out", DEPOT, ["MOVE-1", "MOVE-2"], None),
                ("in", WARD, ["MOVE-1"], None),
                ("back", DEPOT, ["MOVE-2"], "still_on_the_shelf"),
            ], legs
            live = rows(
                """SELECT serial, entity_id FROM serial_unit
                   WHERE entity_id IN (%s, %s) AND state = 'AVAILABLE' ORDER BY serial"""
            )
            assert live == [("MOVE-1", WARD), ("MOVE-2", DEPOT), ("MOVE-3", DEPOT)]
            left = rows(
                """SELECT entity_id, sum(qty_signed)::int FROM stock_movement
                   WHERE entity_id IN (%s, %s) GROUP BY entity_id ORDER BY entity_id"""
            )
            assert left == [(DEPOT, 2), (WARD, 1)], left
            holds = rows(
                """SELECT reason, lift_event_id IS NOT NULL FROM stock_hold
                   WHERE entity_id IN (%s, %s)"""
            )
            assert holds == [("recall_notice", True)], holds
        return {"legs": len(legs)}

    def devices(self) -> dict[str, Any]:
        """One fault although it was sent twice, and one tested spare in its place."""
        with self.admin.connect() as conn:
            found = [
                tuple(row)
                for row in conn.exec_driver_sql(
                    """SELECT h.asset_tag, h.state, h.entity_id FROM hardware h
                       WHERE h.entity_id IN (%s, %s) ORDER BY h.asset_tag""",
                    (DEPOT, WARD),
                )
            ]
            assert found == [
                ("SC-SPARE", "in_use", WARD),
                ("SC-WARD", "quarantined", WARD),
            ], found
            (case,) = conn.exec_driver_sql(
                """SELECT diagnosis, courier, closed_at IS NOT NULL, settled
                   FROM hardware_case WHERE entity_id = %s""",
                (WARD,),
            )
            assert tuple(case) == ("does_not_read", "Rider 7", True, "quarantined")
        return {"cases": 1}
