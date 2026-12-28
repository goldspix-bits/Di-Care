"""Prepare one synthetic shift on a database that has only been migrated.

Two operators share the same site and entity identifiers. Only the first has a
station, stock and rates. Nothing here writes a roster, session, use, count,
invoice or metric. Those must come from the journey itself.
"""

import json
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import Engine, create_engine

from app.finance.contracts.fixture import import_fixture_rates
from app.identity.scope import Scope
from app.patients.keys import PatientKeys
from app.stock.catalogue.service import Catalogue

A, B, SITE, X, GRANT, COVER, SITE_GRANT = (UUID(int=i) for i in (1, 2, 3, 5, 7, 8, 13))
AVERY = UUID("6eab261a-6fc6-4779-bd00-000000000001")
BLAIR = UUID("6eab261a-6fc6-4779-bd00-000000000002")
ISSUER = "http://oidc:8080/realms/di-care-demo"
STATION, LOOP, POLICY = (UUID(int=i) for i in (901, 902, 903))
# Labels need a warehouse assignment. The nurse does not hold one.
KEEPER, STORE_GRANT = UUID(int=2_900), UUID(int=2_901)
STORE = Scope(A, KEEPER, SITE, X, STORE_GRANT)
HEADER = "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n"

# Everything the application login needs, and nothing more. No catalogue writes.
RUNTIME_GRANTS = """
    GRANT EXECUTE ON FUNCTION public.scope_active() TO {role};
    GRANT SELECT ON operator, region, site, billing_entity, site_entity, principal,
        stock_lot, stock_item, kit_recipe, recipe_component, service_rate TO {role};
    GRANT SELECT, INSERT ON observation, import_batch, import_row, external_booking,
        care_session, session_event, service_disposition, command_receipt, serial_use,
        actual_component, stock_movement, count_snapshot, snapshot_movement, count_line,
        variance_case, variance_reason, invoice_fact, comparison_case, metric_run,
        metric_member, metric_value TO {role};
    GRANT INSERT ON event_audit, event_outbox, read_audit TO {role};
    GRANT UPDATE (state, version, station_id, loop_version) ON care_session TO {role};
    GRANT SELECT, UPDATE (state, version) ON serial_unit TO {role};
    GRANT SELECT, UPDATE (operator_id) ON centre_loop, centre_station TO {role};
    GRANT SELECT, INSERT ON loop_hold TO {role};
    GRANT EXECUTE ON FUNCTION public.name_hold_reader(uuid, uuid) TO {role};
    GRANT SELECT, UPDATE (sequence, pending) ON writer_contact TO {role};
    GRANT SELECT, INSERT ON asset_reading TO {role};
    GRANT SELECT ON asset_meter, loop_policy, loop_check, release_evidence, release_check TO {role};
    GRANT SELECT, INSERT, UPDATE (return_event_id) ON asset_fault TO {role};
    GRANT SELECT ON lot_availability, lot_stock TO {role};
    GRANT SELECT, INSERT, UPDATE (cancel_event_id) ON stock_reservation TO {role};
    GRANT SELECT, INSERT, UPDATE (lift_event_id) ON stock_hold TO {role};
    GRANT SELECT, INSERT ON transfer_leg, serial_claim, dispute, dispute_member TO {role};
    GRANT EXECUTE ON FUNCTION public.works_here(uuid) TO {role};
    GRANT SELECT, INSERT ON shift_check TO {role};
    GRANT SELECT, INSERT, UPDATE (closed_event_id, outcome) ON handover_task TO {role};
    GRANT SELECT, INSERT, UPDATE (revoked_at, revoked_event_id) ON sync_device TO {role};
    GRANT EXECUTE ON FUNCTION public.device_proven(uuid, text) TO {role};
    GRANT SELECT, INSERT, UPDATE (status, reason, settled_at) ON sync_result TO {role};
    GRANT SELECT, INSERT, UPDATE (fence, lease_until, attempt, finished_at) ON job_lease TO {role};
    GRANT EXECUTE ON FUNCTION public.covered_at(timestamptz) TO {role};
    GRANT SELECT, INSERT ON adjustment TO {role};
    GRANT SELECT ON adjustment_decision, movement_link TO {role};
    GRANT EXECUTE ON FUNCTION
        public.decide_adjustment(uuid, uuid, text, uuid, text) TO {role};
    GRANT SELECT, INSERT ON expense, export_ack, rate_change,
        evidence_file, expense_detail,
        scheme_import, scheme_row, extraction, extraction_review, bot_phone,
        bot_message, briefing, briefing_decision,
        camera_image TO {role};
    GRANT UPDATE (ended_at, ended_by) ON bot_phone TO {role};
    GRANT SELECT ON rate_decision TO {role};
    GRANT SELECT ON expense_decision, export_line TO {role};
    GRANT EXECUTE ON FUNCTION
        public.decide_expense(uuid, uuid, text, uuid, text),
        public.decide_rate(uuid, uuid, text, uuid, text) TO {role};
    GRANT SELECT, INSERT ON incident, incident_booking, follow_up TO {role};
    GRANT EXECUTE ON FUNCTION public.holds_relation(text) TO {role};
    GRANT SELECT, INSERT ON walk_in, booking_match, match_decision, downtime_entry,
        downtime_review TO {role};
    GRANT SELECT, INSERT, UPDATE (seen_at) ON device_contact TO {role};
    GRANT EXECUTE ON FUNCTION change_hardware(uuid, text, uuid, jsonb), list_hardware(),
        list_hardware_cases() TO {role};
    GRANT SELECT, INSERT ON digest_revision, digest_source, digest_delivery TO {role};
    GRANT EXECUTE ON FUNCTION public.digest_recipients(),
        public.digest_superseded(date, integer) TO {role};
"""
# The store keeper's login. It cannot touch sessions or billing.
STORE_GRANTS = """
    GRANT EXECUTE ON FUNCTION public.scope_active() TO {role};
    GRANT SELECT ON operator, region, site, billing_entity, site_entity, principal TO {role};
    GRANT SELECT, INSERT ON stock_item, unit_conversion, goods_receipt, receipt_line,
        stock_lot, lot_receipt, serial_unit, kit_recipe, recipe_component,
        stock_movement TO {role};
"""


def roster(day: date) -> bytes:
    """Six bookings for one morning."""
    return (
        HEADER
        + "".join(f"SHIFT-{n},{SITE},{day},AM,SYN-{n},HD,PAYER\n" for n in range(1, 7))
    ).encode()


def _people(admin: Engine) -> None:
    with admin.begin() as conn:
        run = conn.exec_driver_sql
        for operator, people in ((A, (AVERY, BLAIR, KEEPER)), (B, (BLAIR,))):
            region = UUID(int=12)
            run("INSERT INTO operator VALUES (%s)", (operator,))
            run("INSERT INTO region VALUES (%s,%s,'north')", (operator, region))
            run(
                "INSERT INTO site VALUES (%s,%s,%s,%s,'Asia/Kolkata')",
                (operator, SITE, region, str(SITE)),
            )
            run("INSERT INTO billing_entity VALUES (%s,%s,'main')", (operator, X))
            run("INSERT INTO site_entity VALUES (%s,%s,%s)", (operator, SITE, X))
            for person in people:
                run(
                    "INSERT INTO principal VALUES (%s,%s,%s,%s)",
                    (operator, person, ISSUER, str(person)),
                )
        for operator, grant, person, relation in (
            (A, GRANT, AVERY, "member"),
            (A, COVER, BLAIR, "member"),
            (A, STORE_GRANT, KEEPER, "warehouse"),
            (B, GRANT, BLAIR, "member"),
        ):
            run(
                """INSERT INTO assignment VALUES (%s,%s,%s,%s,%s,%s,'v1',
                    now()-interval '1 hour',now()+interval '1 day')""",
                (operator, grant, person, SITE, X, relation),
            )
        # The nurse can also choose the site without a billing entity.
        run(
            """INSERT INTO assignment VALUES (%s,%s,%s,%s,NULL,'member','v1',
                now()-interval '1 hour',now()+interval '1 day')""",
            (A, SITE_GRANT, AVERY, SITE),
        )
        run(
            """INSERT INTO centre_loop (operator_id,site_id,entity_id,loop_id,version,
                status,policy_id,released_at,release_until,confirmed_version,confirmed_at,
                confirmed_until)
               VALUES (%s,%s,%s,%s,1,'released',%s,now(),now()+interval '4 hours',1,now(),
                now()+interval '4 hours')""",
            (A, SITE, X, LOOP, POLICY),
        )
        run(
            """INSERT INTO centre_station (operator_id,site_id,entity_id,station_id,loop_id)
               VALUES (%s,%s,%s,%s,%s)""",
            (A, SITE, X, STATION, LOOP),
        )


def _rates(admin: Engine) -> None:
    rates = [
        dict(
            operator_id=str(A),
            site_id=str(SITE),
            entity_id=str(X),
            key=dict(
                setting="centre", payer="PAYER", contract="SYN-26", package="HD",
                service="HD-" + ownership,
            ),
            effective_from="2020-01-01",
            effective_until=None,
            price=dict(
                amount_minor=amount, currency="INR", rate_revision=str(UUID(int=revision)),
                mapping_revision=str(UUID(int=2_100)), package_version=1,
                disposition=ownership,
            ),
        )
        for revision, ownership, amount in (
            (2_001, "FIRST", 250_000),
            (2_002, "REPEAT", 180_000),
            (2_003, "BYO", 150_000),
        )
    ]  # fmt: skip
    with admin.begin() as conn:
        import_fixture_rates(conn, json.dumps(rates))


def _stock(store: Engine, today: date) -> None:
    """Ten dialyzers with five labels, and supplies for the kit."""
    catalogue = Catalogue(store)
    later = today + timedelta(days=90)
    for n, (code, quantity, expiry) in enumerate(
        (("DZ", "10", later), ("TUBING", "20", later), ("SALINE", "20", later),
         ("SALINE-ALT", "5", later))
    ):  # fmt: skip
        item, conversion = UUID(int=3_000 + n), UUID(int=3_100 + n)
        catalogue.add_item(STORE, item, code, "each")
        catalogue.add_conversion(STORE, conversion, item, 1, "each", "1")
        catalogue.receive(
            STORE, UUID(int=3_200 + n), "supplier", f"GRN-{n}", UUID(int=3_300 + n), item,
            conversion, quantity, UUID(int=3_400 + n), "LOT-" + code, expiry,
            UUID(int=3_500 + n),
        )  # fmt: skip
    catalogue.add_recipe(
        STORE, UUID(int=3_600), "HD-KIT", 1,
        [(UUID(int=3_601), UUID(int=3_001), "1"), (UUID(int=3_602), UUID(int=3_002), "0.5")],
    )  # fmt: skip
    for n in range(1, 6):
        catalogue.issue_label(
            STORE, UUID(int=3_700 + n), f"SYN-DZ-{n}", "OPERATOR", 2, "WAREHOUSE",
            UUID(int=3_400), UUID(int=3_500),
        )  # fmt: skip
    # The third patient brings a dialyzer from home.
    catalogue.issue_label(
        STORE, UUID(int=3_750), "SYN-OWN-3", "BYO", 5, "CHAIRSIDE",
        patient_ref=PatientKeys(synthetic=True).patient_id(A, "SYN-3"), provenance_ref="synthetic:own-3",
    )  # fmt: skip


def seed(admin: Engine, runtime_role: str, store_role: str, password: str) -> date:
    """Create both logins, seed the shift and return its date at the site."""
    with admin.begin() as conn:
        for role, grants in (
            (runtime_role, RUNTIME_GRANTS),
            (store_role, STORE_GRANTS),
        ):
            conn.exec_driver_sql(
                f"CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"
            )
            conn.exec_driver_sql(grants.format(role=role))
    _people(admin)
    _rates(admin)
    with admin.connect() as conn:
        today: date = conn.exec_driver_sql(
            "SELECT timezone('Asia/Kolkata', now())::date"
        ).scalar_one()
    store = create_engine(admin.url.set(username=store_role, password=password))
    _stock(store, today)
    store.dispose()
    return today
