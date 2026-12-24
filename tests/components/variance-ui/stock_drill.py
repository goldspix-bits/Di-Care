"""One lot with a count difference, for the browser suite.

Blair counts and asks. Avery has the second factor and decides. The movements are
checked afterwards without the application.
"""

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine

STORE_Y, ITEM = UUID(int=6), UUID(int=3_900)
GRANTS = """
    GRANT EXECUTE ON FUNCTION public.decide_adjustment(uuid, uuid, text, uuid, text)
        TO {role};
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO {role}
"""


class StockDrill:
    def __init__(
        self, admin: Engine, role: str, store: str, password: str, shift: Any, day: date
    ) -> None:
        self.admin, self.role, self.shift, self.day = admin, role, shift, day
        self.store = admin.url.set(username=store, password=password)
        self.owner = (shift["A"], shift["SITE"], STORE_Y)

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        a, site, x = self.owner
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=str(a), site_id=str(site), entity_id=str(x),
                           principal_id=str(person), assignment_id=str(UUID(int=n))),
            )
            for person, role, n in (
                (self.shift["BLAIR"], "capture", 2_920),
                (self.shift["AVERY"], "checker", 2_921),
            )
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        """A second entity with one lot of 140."""
        from app.identity.scope import Scope
        from app.stock.catalogue.service import Catalogue

        a, site, x = self.owner
        keeper, grant = self.shift["KEEPER"], UUID(int=2_922)
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run("INSERT INTO billing_entity VALUES (%s,%s,'second')", (a, x))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (a, site, x))
            for person, role, n in (
                (self.shift["BLAIR"], "member", 2_920),
                (self.shift["AVERY"], "checker", 2_921),
                (keeper, "warehouse", 2_922),
            ):
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (a, UUID(int=n), person, site, x, role),
                )
        store = create_engine(self.store)
        scope, catalogue = Scope(a, keeper, site, x, grant), Catalogue(store)
        catalogue.add_item(scope, ITEM, "GLOVES", "box")
        catalogue.add_conversion(scope, UUID(int=3_901), ITEM, 1, "box", "1")
        catalogue.receive(
            scope, UUID(int=3_902), "supplier", "GRN-DRILL", UUID(int=3_903), ITEM,
            UUID(int=3_901), "140", UUID(int=3_904), "LOT-GLOVES",
            self.day + timedelta(days=90), UUID(int=3_905),
        )  # fmt: skip
        store.dispose()
        return {"entity": str(x), "lot": "LOT-GLOVES"}

    def verify(self) -> dict[str, Any]:
        """One count, one request, one decision by somebody else, one movement."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (ITEM,)).all()]

            moved = rows(
                """SELECT m.kind, trim_scale(m.qty_signed)::text
                   FROM stock_movement m JOIN stock_lot l
                     ON (l.operator_id, l.id) = (m.operator_id, m.lot_id)
                   WHERE l.item_id = %s ORDER BY m.created_at"""
            )
            assert moved == [("receipt", "140"), ("adjustment", "-12")], moved
            decided = rows(
                """SELECT a.actor_id, d.actor_id, d.verdict, a.cause
                   FROM adjustment a
                   JOIN adjustment_decision d
                     ON (d.operator_id, d.adjustment_id) = (a.operator_id, a.id)
                   JOIN stock_lot l ON (l.operator_id, l.id) = (a.operator_id, a.lot_id)
                   WHERE l.item_id = %s"""
            )
            blair, avery = self.shift["BLAIR"], self.shift["AVERY"]
            assert decided == [(blair, avery, "approve", "box_damaged")], decided
            counted = rows("SELECT id FROM count_line WHERE item_id = %s")
            assert len(counted) == 1
        return {"movements": len(moved)}
