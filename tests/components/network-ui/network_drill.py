"""The head office, a nurse and a manager at two places of their own, for the browser suite."""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

PLACES = (UUID(int=41), UUID(int=42))
# What the figures are counted from. An installation always gives these.
GRANTS = """
    GRANT SELECT ON place_setting, asset_name TO {role};
    GRANT SELECT ON asset_fault, asset_meter, asset_reading, care_session, follow_up,
        import_row, incident_booking, loop_check, loop_hold, loop_policy, observation,
        reuse_release, serial_use, session_event, shift_check TO {role};
    GRANT SELECT ON count_line, kit_recipe, lot_availability, recipe_component,
        serial_unit, stock_hold, stock_item, stock_lot, stock_movement,
        stock_reservation, variance_case TO {role};
    GRANT SELECT, INSERT ON month_total TO {role};
    GRANT EXECUTE ON FUNCTION public.colleagues() TO {role};
"""


class NetworkDrill:
    def __init__(self, admin: Engine, role: str, shift: Any) -> None:
        self.admin, self.role = admin, role
        self.at = (shift["A"], shift["SITE"])
        self.people = (
            (shift["BLAIR"], "headoffice", PLACES[0], UUID(int=2_986)),
            (shift["BLAIR"], "headoffice", PLACES[1], UUID(int=2_987)),
            (shift["AVERY"], "capture", PLACES[0], UUID(int=2_988)),
            (shift["AVERY"], "manager", PLACES[1], UUID(int=2_989)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        operator, site = (str(value) for value in self.at)
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=operator, site_id=site, entity_id=str(entity),
                           principal_id=str(person), assignment_id=str(grant)),
            )
            for person, role, entity, grant in self.people
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        operator, site = self.at
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            for entity in PLACES:
                run(
                    "INSERT INTO billing_entity VALUES (%s,%s,%s)",
                    (operator, entity, f"network-{entity.int}"),
                )
                run(
                    "INSERT INTO site_entity VALUES (%s,%s,%s)",
                    (operator, site, entity),
                )
            for person, role, entity, grant in self.people:
                relation = "member" if role == "capture" else role
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (operator, grant, person, site, entity, relation),
                )
        return {"places": [str(entity) for entity in PLACES]}
