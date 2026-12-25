"""Compare a restored database with its source, row for row."""

import os

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

source = make_url(os.environ["DATABASE_URL"])
assert source.host == "postgres" and source.database == "di_care"
snapshots = []
for name in ("scope_roster", "scope_roster_restore"):
    engine = create_engine(source.set(database=name))
    with engine.connect() as conn:
        tables: list[str] = list(
            conn.exec_driver_sql(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"
            )
            .scalars()
            .all()
        )
        snapshots.append(
            {
                table: conn.exec_driver_sql(
                    f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {table} t"
                ).one()
                for table in tables
            }
        )
    engine.dispose()
original, restored = snapshots
assert original == restored
for table in (
    "care_session",
    "session_event",
    "service_disposition",
    "assignment",
    "serial_use",
    "actual_component",
    "stock_movement",
    "count_line",
    "snapshot_movement",
    "variance_case",
    "variance_reason",
    "invoice_fact",
    "comparison_case",
    "metric_run",
    "metric_member",
    "metric_value",
    "cover_grant",
    "policy_binding",
    "step_up_proof",
    "loop_hold",
    "writer_contact",
    "asset_meter",
    "loop_check",
    "asset_reading",
    "asset_fault",
    "release_evidence",
    "release_check",
    "stock_reservation",
    "stock_hold",
    "transfer_leg",
    "serial_claim",
    "dispute",
    "dispute_member",
    "shift_check",
    "handover_task",
    "sync_device",
    "sync_result",
    "job_lease",
    "adjustment",
    "adjustment_decision",
    "movement_link",
    "evidence_file",
    "expense_detail",
    "scheme_import",
    "scheme_row",
    "extraction",
    "extraction_review",
    "bot_phone",
    "bot_message",
    "briefing",
    "briefing_decision",
    "camera_image",
    "asset_name",
    "month_total",
    "installation",
    "usage_choice",
    "usage_report",
    "rate_change",
    "rate_decision",
    "expense",
    "expense_decision",
    "export_line",
    "export_ack",
    "incident",
    "incident_booking",
    "follow_up",
    "digest_revision",
    "digest_source",
    "digest_delivery",
    "access_request",
    "access_decision",
    "access_end",
    "place_request",
    "place_decision",
    "place_setting",
    "reuse_policy",
    "reuse_decision",
    "reuse_release",
    "serial_discard",
    "opening_count",
    "opening_signature",
    "label_reprint",
    "supplier_return",
    "walk_in",
    "booking_match",
    "match_decision",
    "downtime_entry",
    "downtime_review",
    "hardware",
    "hardware_case",
    "device_contact",
):
    assert original[table][0] > 0, table
print(f"Verified {len(original)} restored tables against their source.")
