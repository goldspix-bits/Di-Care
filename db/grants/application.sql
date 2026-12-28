-- Every right of the login that the service uses. {role} is its name.
-- It owns no table, so the rules of each row always hold for it.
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
GRANT SELECT, INSERT ON month_total TO {role};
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

-- Figures that a job keeps ready for the head office.
GRANT SELECT ON network_figure TO {role};
GRANT EXECUTE ON FUNCTION public.network_figures(text, text, text, boolean) TO {role};

-- Receiving, labels, the first count, transfers and returns.
GRANT SELECT, INSERT ON stock_item, unit_conversion, goods_receipt, receipt_line,
    stock_lot, lot_receipt, serial_unit, opening_count, opening_signature,
    label_reprint, supplier_return TO {role};
GRANT EXECUTE ON FUNCTION public.transfer_places() TO {role};

-- Reuse of dialyzers.
GRANT SELECT, INSERT ON reuse_policy, reuse_release, serial_discard TO {role};
GRANT SELECT ON reuse_decision TO {role};
GRANT EXECUTE ON FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text) TO {role};

-- Decisions with a second factor, and the release of a loop.
GRANT SELECT, INSERT, UPDATE (consumed_event) ON step_up_proof TO {role};
GRANT EXECUTE ON FUNCTION public.release_loop(uuid, uuid, bigint, integer, uuid[], uuid,
    text) TO {role};

-- People, places, names and the search of the audit.
GRANT SELECT ON asset_name TO {role};
GRANT EXECUTE ON FUNCTION public.colleagues() TO {role};
GRANT EXECUTE ON FUNCTION public.account_assignments(text, text),
    public.request_access(uuid, text, text, text, text, timestamptz, timestamptz, text),
    public.decide_access(uuid, uuid, text, uuid, text),
    public.end_access(uuid, uuid, text), public.list_access() TO {role};
GRANT SELECT ON place_request, place_decision, place_setting TO {role};
GRANT EXECUTE ON FUNCTION public.account_places(text, text),
    public.save_place_setting(uuid, integer, text, text, text, text, integer),
    public.request_place(uuid, text, text, text, text, text, text, text),
    public.decide_place(uuid, uuid, text, uuid, text) TO {role};
GRANT EXECUTE ON FUNCTION public.search_audit(timestamptz, timestamptz, uuid, text, uuid,
    boolean, timestamptz, text, bigint, integer) TO {role};

-- The switch for reports about this installation.
GRANT EXECUTE ON FUNCTION public.read_usage_reporting(),
    public.choose_usage_reporting(boolean, bigint) TO {role};
