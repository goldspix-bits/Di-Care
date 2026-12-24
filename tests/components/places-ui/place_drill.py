"""One new centre, for the browser suite. It runs after the drill of the people.

A third administrator, who is only known here, has asked for it. Avery approves it with
the second factor, chooses it by its name and changes how it looks.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine

from app.identity.access import Access, FixedRoles
from app.places.contracts import NewSite, PlaceRequest
from app.places.service import request_place

GRANTS = """
    GRANT SELECT ON place_request, place_decision, place_setting TO {role};
    GRANT EXECUTE ON FUNCTION public.account_places(text, text),
        public.save_place_setting(uuid, integer, text, text, text, text, integer),
        public.request_place(uuid, text, text, text, text, text, text, text),
        public.decide_place(uuid, uuid, text, uuid, text) TO {role}
"""


class PlaceDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, issuer: str, helper: str
    ) -> None:
        self.admin, self.runtime, self.role = admin, runtime, role
        self.issuer, self.helper = issuer, helper

    def prepare(self) -> dict[str, Any]:
        with self.admin.begin() as conn:
            conn.exec_driver_sql(GRANTS.format(role=self.role))
        access = Access(self.runtime, self.issuer, (), FixedRoles(), from_database=True)
        (binding,) = access.held(self.helper)
        request_place(
            access, self.helper, binding, uuid4(),
            PlaceRequest(
                requested_at=datetime.now(UTC), place_name="South Centre",
                site=NewSite(code="SOUTH", region_code="R-SOUTH", timezone="Asia/Kolkata"),
                entity="new", entity_code="SOUTH-CARE", reason="second_centre",
            ),
        )  # fmt: skip
        return {}

    def verify(self) -> dict[str, Any]:
        """One site with two administrators, and three versions of its look."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(row) for row in conn.exec_driver_sql(sql).all()]

            assert rows(
                """SELECT a.relation, count(DISTINCT a.principal_id) FROM assignment a
                   JOIN site s ON (s.operator_id, s.id) = (a.operator_id, a.site_id)
                   WHERE s.local_key = 'SOUTH' GROUP BY 1"""
            ) == [("admin", 2)]
            looks = rows(
                """SELECT v.revision, v.brand_name, v.colour, v.restored_from
                   FROM place_setting v
                   JOIN site s ON (s.operator_id, s.id) = (v.operator_id, v.site_id)
                   WHERE s.local_key = 'SOUTH' ORDER BY 1"""
            )
            assert looks == [
                (1, "Di-Care", "#103d39", None), (2, "South Kidney Care", "#5b2a86", None),
                (3, "Di-Care", "#103d39", 1),
            ], looks  # fmt: skip
        return {"looks": len(looks)}
