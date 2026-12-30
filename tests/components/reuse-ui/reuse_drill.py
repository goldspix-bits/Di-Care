"""One kind of dialyzer whose reuse is asked for, and one patient, for the browser suite.

Avery is the medical director and has the second factor. Blair is a technician, who
gives care, tests and discards. The rows are checked afterwards without the application.
"""

from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine

from app.patients.keys import PatientKeys

PLACE, ITEM, TUBING = UUID(int=24), UUID(int=3_950), UUID(int=3_951)
STATION, LOOP, RECIPE = UUID(int=3_952), UUID(int=3_953), UUID(int=3_954)
LOTS = {ITEM: UUID(int=3_955), TUBING: UUID(int=3_956)}
RECEIPTS = {ITEM: UUID(int=3_957), TUBING: UUID(int=3_958)}
GRANTS = """
    GRANT SELECT, INSERT ON reuse_policy, reuse_release, serial_discard TO {role};
    GRANT SELECT ON reuse_decision TO {role};
    GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO {role};
    GRANT EXECUTE ON FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text) TO {role}
"""
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


class ReuseDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, store: str, password: str,
        shift: Any, day: date, issuer: str,
    ) -> None:  # fmt: skip
        self.admin, self.runtime, self.role, self.day = admin, runtime, role, day
        self.issuer = issuer
        self.store = admin.url.set(username=store, password=password)
        self.operator, self.site = shift["A"], shift["SITE"]
        self.people = (
            (shift["AVERY"], "medical", UUID(int=2_982)),
            (shift["BLAIR"], "technician", UUID(int=2_983)),
            (shift["KEEPER"], "manager", UUID(int=2_984)),
            (shift["KEEPER"], "warehouse", UUID(int=2_985)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=str(self.operator), site_id=str(self.site),
                           entity_id=str(PLACE), principal_id=str(person),
                           assignment_id=str(grant)),
            )
            for person, role, grant in self.people[:2]
        ]  # fmt: skip

    def _binding(self, wanted: str) -> Any:
        from app.identity.access import Binding
        from app.identity.scope import Scope

        (found,) = (row for row in self.people if row[1] == wanted)
        person, role, grant = found
        scope = Scope(self.operator, person, self.site, PLACE, grant)
        return Binding(subject=str(person), role=role, scope=scope)

    def _access(self, *bindings: Any) -> Any:
        from app.identity.access import Access, FixedRoles

        return Access(
            self.runtime,
            self.issuer,
            bindings,
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        )

    def prepare(self) -> dict[str, Any]:
        from app.stock.catalogue.service import Catalogue
        from app.stock.reuse.contracts import ReusePolicyRequest
        from app.stock.reuse.service import request_policy

        place = (self.operator, self.site, PLACE)
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run(
                "INSERT INTO billing_entity VALUES (%s,%s,'reuse')",
                (self.operator, PLACE),
            )
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", place)
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (self.operator, grant, person, self.site, PLACE, role),
                )
            run(
                """INSERT INTO centre_loop (operator_id, site_id, entity_id, loop_id,
                    version, status, policy_id, released_at, release_until,
                    confirmed_version, confirmed_at, confirmed_until)
                   VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '1 hour',1,
                    now(),now()+interval '1 hour')""",
                (*place, LOOP, uuid4()),
            )
            run(
                """INSERT INTO centre_station (operator_id, site_id, entity_id,
                    station_id, loop_id) VALUES (%s,%s,%s,%s,%s)""",
                (*place, STATION, LOOP),
            )
        store = create_engine(self.store)
        scope, catalogue = self._binding("warehouse").scope, Catalogue(store)
        for item, code in ((ITEM, "DZ-REUSE"), (TUBING, "TUBING-REUSE")):
            unit = uuid4()
            catalogue.add_item(scope, item, code, "each")
            catalogue.add_conversion(scope, unit, item, 1, "each", "1")
            catalogue.receive(
                scope, uuid4(), "supplier", code, uuid4(), item, unit, "10", LOTS[item],
                f"LOT-{code}", date(2099, 1, 1), RECEIPTS[item],
            )  # fmt: skip
        catalogue.add_recipe(
            scope, RECIPE, "KIT-REUSE", 1, [(uuid4(), TUBING, "1")]
        )  # fmt: skip
        store.dispose()
        manager = self._binding("manager")
        request_policy(
            self._access(manager), manager.subject, manager, uuid4(),
            ReusePolicyRequest(
                requested_at=datetime.now(UTC), item_id=ITEM, max_uses=3,
                evidence_ref="IFU-7", reason="maker_permits",
            ),
        )  # fmt: skip
        return {"entity": str(PLACE)}

    def treat(self) -> dict[str, Any]:
        """Three labels, one finished treatment, and the next one of the same patient."""
        from app.sessions.contracts import FinishRequest, StartRequest
        from app.sessions.service import (
            commit_roster,
            finish_session,
            read_roster,
            start_session,
        )
        from app.stock.catalogue.service import Catalogue
        from app.stock.issue.contracts import UseRequest
        from app.stock.issue.ledger import LedgerStock
        from app.stock.issue.service import record_use

        store = create_engine(self.store)
        for serial in ("REUSE-1", "REUSE-2", "REUSE-3"):
            Catalogue(store).issue_label(
                self._binding("warehouse").scope, uuid4(), serial, "OPERATOR", 1,
                "WAREHOUSE", LOTS[ITEM], RECEIPTS[ITEM],
            )  # fmt: skip
        store.dispose()
        nurse = self._binding("technician")
        who = (self._access(nurse), nurse.subject, nurse)

        def now() -> datetime:
            return datetime.now(UTC)

        content = (
            HEADER
            + "".join(
                f"REUSE-{n},{self.site},{self.day},{shift},P-REUSE,HD,PAYER\n"
                for n, shift in ((1, "AM"), (2, "PM"))
            )
        ).encode()
        commit_roster(
            *who, uuid4(), content, sha256(content).hexdigest(), self.day, now()
        )
        booked = {
            view.source_booking_id: view
            for view in read_roster(*who, self.day).sessions
        }
        running = start_session(
            *who, uuid4(), booked["REUSE-1"].session_id, 1,
            StartRequest(
                occurred_at=now(), station_id=STATION, loop_id=LOOP, loop_version=1,
                patient_confirmed=True,
            ),
        ).result.session  # fmt: skip
        line = {"line_id": uuid4(), "lot_id": LOTS[TUBING], "quantity": "1"}
        running = record_use(
            *who, uuid4(), running.session_id, running.version,
            UseRequest.model_validate({
                "occurred_at": now(), "serial": "REUSE-1", "serial_version": 0,
                "capture": "barcode", "kit": {"recipe_id": RECIPE, "components": [line]},
            }),
        ).result.session  # fmt: skip
        finish_session(
            *who, uuid4(), running.session_id, running.version,
            FinishRequest(occurred_at=now(), outcome="completed"), LedgerStock(),
        )  # fmt: skip
        return {"next": str(booked["REUSE-2"].session_id)}

    def verify(self) -> dict[str, Any]:
        """Approved by somebody else, tested once, and one unit out of stock and one replaced."""
        with self.admin.connect() as conn:

            def rows(sql: str) -> list[tuple[Any, ...]]:
                return [tuple(r) for r in conn.exec_driver_sql(sql, (PLACE,)).all()]

            assert rows(
                """SELECT p.actor_id <> d.actor_id, d.verdict, d.proof_id IS NOT NULL
                   FROM reuse_policy p JOIN reuse_decision d ON d.policy_id = p.id
                   WHERE p.entity_id = %s"""
            ) == [(True, "approve", True)]
            units = rows(
                """SELECT serial, state, max_uses FROM serial_unit
                   WHERE entity_id = %s ORDER BY serial"""
            )
            assert [(serial, most) for serial, _, most in units] == [
                (f"REUSE-{n}", 3) for n in (1, 2, 3)
            ]
            assert units[1][1] == "DISCARDED"
            # Both units of the running session, the second in place of the first.
            assert rows(
                """SELECT s.serial, u.use_no, p.serial, u.replaced_reason
                   FROM serial_use u JOIN serial_unit s ON s.id = u.serial_id
                   LEFT JOIN serial_use b ON b.id = u.replaces
                   LEFT JOIN serial_unit p ON p.id = b.serial_id
                   WHERE u.entity_id = %s ORDER BY u.created_at"""
            ) == [
                ("REUSE-1", 1, None, None),
                ("REUSE-1", 2, None, None),
                ("REUSE-3", 1, "REUSE-1", "clotted"),
            ]
            assert rows(
                """SELECT after_use, volume_pct, passed FROM reuse_release
                   WHERE entity_id = %s"""
            ) == [(1, 92, True)]
            moved = rows(
                """SELECT kind FROM stock_movement
                   WHERE entity_id = %s AND serial_id IS NOT NULL ORDER BY created_at"""
            )
            assert moved == [("issue",), ("discard",), ("issue",)], moved
        return {"units": len(units)}
