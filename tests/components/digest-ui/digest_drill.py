"""One finished week with a corrected report, for the browser suite.

Avery manages this place. Blair manages another one and must see nothing of it.
Care that was delivered last week cannot be recorded today, so its rows are
entered directly. The application makes both revisions of the report.
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine

ENTITY, ITEM = UUID(int=2_940), UUID(int=3_950)
GRANTS = """
    GRANT SELECT, INSERT ON public.digest_revision, public.digest_source,
        public.digest_delivery TO {role};
    GRANT EXECUTE ON FUNCTION public.digest_recipients(),
        public.digest_superseded(date, integer) TO {role};
    GRANT SELECT ON public.incident, public.incident_booking, public.follow_up TO {role}
"""
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"


class DigestDrill:
    def __init__(
        self, admin: Engine, runtime: Engine, role: str, store: str, password: str,
        shift: Any,
    ) -> None:  # fmt: skip
        self.admin, self.runtime, self.role, self.shift = admin, runtime, role, shift
        self.store = admin.url.set(username=store, password=password)
        self.owner = (shift["A"], shift["SITE"], ENTITY)
        self.people = (
            (shift["AVERY"], "manager", UUID(int=2_941)),
            (shift["BLAIR"], "capture", UUID(int=2_942)),
            (shift["KEEPER"], "warehouse", UUID(int=2_943)),
        )

    def bindings(self) -> list[dict[str, Any]]:
        """Known to the service from the start. They work once `prepare` has run."""
        a, site, x = map(str, self.owner)
        return [
            dict(
                subject=str(person), role=role,
                scope=dict(operator_id=a, site_id=site, entity_id=x,
                           principal_id=str(person), assignment_id=str(grant)),
            )
            for person, role, grant in self.people[:2]
        ]  # fmt: skip

    def prepare(self) -> dict[str, Any]:
        from hashlib import sha256

        from app.identity.access import Access, Binding, FixedRoles
        from app.identity.scope import Scope, scoped_transaction
        from app.patients.keys import PatientKeys
        from app.reporting.digest.contracts import RevisionRequest
        from app.reporting.digest.service import revise_digest, run_monday
        from app.sessions.service import commit_roster
        from app.stock.catalogue.service import Catalogue
        from app.stock.counts.contracts import CountRequest
        from app.stock.counts.service import record_count

        a, site, x = self.owner
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run(GRANTS.format(role=self.role))
            run("INSERT INTO billing_entity VALUES (%s,%s,'fourth')", (a, x))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (a, site, x))
            for person, role, grant in self.people:
                run(
                    """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                        now()-interval '1 hour',now()+interval '1 day')""",
                    (a, grant, person, site, x, role),
                )
        scopes = [Scope(a, person, site, x, grant) for person, _, grant in self.people]
        manager, nurse = (
            Binding(subject=str(person), role=role, scope=scope)
            for (person, role, _), scope in zip(self.people[:2], scopes, strict=False)
        )
        access = Access(
            self.runtime,
            self.shift["ISSUER"],
            (manager, nurse),
            FixedRoles(),
            patients=PatientKeys(synthetic=True),
        )
        with scoped_transaction(self.runtime, manager.scope) as conn:
            today: date = conn.exec_driver_sql(
                "SELECT timezone(timezone, now())::date FROM site"
            ).scalar_one()
        week = today - timedelta(days=today.weekday() + 7)

        # Three delivered sessions: one scanned, one typed in, one without any use.
        rows = "".join(
            f"WEEK-{n},{site},{week + timedelta(days=n)},AM,SYN-W{n},HD,PAYER\n"
            for n in (1, 2, 3)
        )
        roster = (HEADER + rows).encode()
        now = datetime.now(UTC)
        commit_roster(
            access, nurse.subject, nurse, uuid4(), roster,
            sha256(roster).hexdigest(), today, now,
        )  # fmt: skip
        with self.admin.begin() as conn:
            run = conn.exec_driver_sql
            run("SET LOCAL session_replication_role = replica")
            for n, capture in ((1, "barcode"), (2, "manual"), (3, None)):
                started = datetime.combine(week + timedelta(days=n), time(6), UTC)
                session, patient = run(
                    """SELECT s.id, s.patient_ref FROM care_session s
                       JOIN import_row r ON (r.operator_id, r.batch_id, r.line)
                            = (s.operator_id, s.batch_id, s.line)
                       WHERE s.entity_id = %s
                         AND r.payload->>'source_booking_id' = %s""",
                    (x, f"WEEK-{n}"),
                ).one()
                run(
                    """UPDATE care_session SET state='completed', station_id=%s,
                           loop_version=1 WHERE id=%s""",
                    (self.shift["STATION"], session),
                )
                for ordinal, kind in ((2, "started"), (3, "completed")):
                    run(
                        """INSERT INTO session_event (operator_id,site_id,entity_id,
                               session_id,ordinal,kind,event_id,observed_at,actor_id)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (*self.owner, session, ordinal, kind, uuid4(),
                         started + timedelta(hours=ordinal), nurse.subject),
                    )  # fmt: skip
                if capture:
                    run(
                        """INSERT INTO serial_use (operator_id,site_id,entity_id,
                               session_id,serial_id,use_no,patient_ref,capture,
                               verification_kind,verified_by,event_id,actor_id)
                           VALUES (%s,%s,%s,%s,%s,1,%s,%s,'operator_lot',%s,%s,%s)""",
                        (*self.owner, session, uuid4(), patient, capture,
                         nurse.subject, uuid4(), nurse.subject),
                    )  # fmt: skip

        # One count that is 12 below the records.
        store = create_engine(self.store)
        catalogue, unit, lot = Catalogue(store), UUID(int=3_951), UUID(int=3_954)
        catalogue.add_item(scopes[2], ITEM, "FILTERS", "box")
        catalogue.add_conversion(scopes[2], unit, ITEM, 1, "box", "1")
        catalogue.receive(
            scopes[2], UUID(int=3_952), "supplier", "GRN-WEEK", UUID(int=3_953), ITEM,
            unit, "140", lot, "LOT-FILTERS", today + timedelta(days=90),
            UUID(int=3_955),
        )  # fmt: skip
        store.dispose()
        count = CountRequest.model_validate(
            dict(
                counted_at=datetime.now(UTC),
                lines=[dict(item_id=ITEM, lot_id=lot, observed="128",
                            unit_cost=dict(minor=60_000, currency="INR"))],
            )
        )  # fmt: skip
        record_count(access, nurse.subject, nurse, uuid4(), count, None)

        first = run_monday(access, manager.subject, manager)
        assert first is not None
        again = RevisionRequest(
            requested_at=datetime.now(UTC), previous_revision=1, reason="late_scans"
        )
        done = revise_digest(access, manager.subject, manager, uuid4(), week, again)
        return {
            "entity": str(x),
            "week": str(week),
            "first": str(first),
            "second": str(done.result.digest.digest_id),
            "hash": done.result.digest.content_hash,
        }

    def end_role(self) -> dict[str, Any]:
        with self.admin.begin() as conn:
            ended = conn.exec_driver_sql(
                "UPDATE assignment SET revoked_at=now() WHERE operator_id=%s AND id=%s",
                (self.owner[0], self.people[0][2]),
            )
            assert ended.rowcount == 1
        return {"ended": True}
