export function endAccess(input) {
    return apiPost(`/api/v1/access-grants/${encodeURIComponent(input.grant_id)}/end`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestAccess(input) {
    return apiPost(`/api/v1/access-requests`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideAccess(input) {
    return apiPost(`/api/v1/access-requests/${encodeURIComponent(input.request_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function openOutage(input) {
    return apiPost(`/api/v1/assets/${encodeURIComponent(input.asset_id)}/outages`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function searchAudit(input) {
    return apiGet(`/api/v1/audit` +
        queryString({
            since: input.since,
            until: input.until,
            person: input.person,
            object_ref: input.object_ref,
            patient: input.patient,
            refused_only: input.refused_only,
            before: input.before,
        }), input.signal);
}
export function readAvailability(input) {
    return apiGet(`/api/v1/availability` + queryString({ day: input.day }), input.signal);
}
export function compareDay(input) {
    return apiPost(`/api/v1/billing/comparisons`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function importInvoices(input) {
    return apiPost(`/api/v1/billing/invoices`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readBillingReviews(input) {
    return apiGet(`/api/v1/billing/reviews` +
        queryString({
            state: input.state,
            cursor: input.cursor,
            limit: input.limit,
        }), input.signal);
}
export function readBillingReview(input) {
    return apiGet(`/api/v1/billing/reviews/${encodeURIComponent(input.session_id)}`, input.signal);
}
export function recordUndelivered(input) {
    return apiPost(`/api/v1/bookings/${encodeURIComponent(input.booking_id)}/outcome`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function readBot(input) {
    return apiGet(`/api/v1/bot`, input.signal);
}
export function sendTestMessage(input) {
    return apiPost(`/api/v1/bot/messages` +
        queryString({
            message_id: input.message_id,
            sent_at: input.sent_at,
            group: input.group,
        }), input.csrf, input.body, "application/octet-stream", input.signal, { "X-Bot-Sender": String(input.sender) });
}
export function enrolPhone(input) {
    return apiPost(`/api/v1/bot/phones`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function endPhone(input) {
    return apiPost(`/api/v1/bot/phones/${encodeURIComponent(input.phone_id)}/end`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideBriefing(input) {
    return apiPost(`/api/v1/briefings/${encodeURIComponent(input.briefing_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readCameraTrial(input) {
    return apiGet(`/api/v1/camera-trial`, input.signal);
}
export function sendCameraImage(input) {
    return apiPost(`/api/v1/camera-trial/${encodeURIComponent(input.camera)}/images` +
        queryString({ taken_at: input.taken_at }), input.csrf, input.body, "application/octet-stream", input.signal, { "Idempotency-Key": String(input.key) });
}
export function recordCount(input) {
    return apiPost(`/api/v1/counts`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readCount(input) {
    return apiGet(`/api/v1/counts/${encodeURIComponent(input.count_id)}`, input.signal);
}
export function listDevices(input) {
    return apiGet(`/api/v1/devices`, input.signal);
}
export function readWorkingCopy(input) {
    return apiGet(`/api/v1/devices/${encodeURIComponent(input.device_id)}/copy`, input.signal);
}
export function enrolDevice(input) {
    return apiPost(`/api/v1/devices/${encodeURIComponent(input.device_id)}/enrol`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function revokeDevice(input) {
    return apiPost(`/api/v1/devices/${encodeURIComponent(input.device_id)}/revoke`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function syncDevice(input) {
    return apiPost(`/api/v1/devices/${encodeURIComponent(input.device_id)}/sync`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, {});
}
export function listDigests(input) {
    return apiGet(`/api/v1/digests`, input.signal);
}
export function reviseDigest(input) {
    return apiPost(`/api/v1/digests/weeks/${encodeURIComponent(input.week_start)}/revisions`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readRollup(input) {
    return apiGet(`/api/v1/digests/weeks/${encodeURIComponent(input.week_start)}/rollup`, input.signal);
}
export function readDigest(input) {
    return apiGet(`/api/v1/digests/${encodeURIComponent(input.digest_id)}`, input.signal);
}
export function readBriefing(input) {
    return apiGet(`/api/v1/digests/${encodeURIComponent(input.digest_id)}/briefing`, input.signal);
}
export function draftBriefing(input) {
    return apiPost(`/api/v1/digests/${encodeURIComponent(input.digest_id)}/briefing`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readDigestPdf(input) {
    return apiBlob(`/api/v1/digests/${encodeURIComponent(input.digest_id)}/pdf`, input.signal);
}
export function readDisputes(input) {
    return apiGet(`/api/v1/disputes`, input.signal);
}
export function readPaperEntries(input) {
    return apiGet(`/api/v1/downtime`, input.signal);
}
export function enterFromPaper(input) {
    return apiPost(`/api/v1/downtime/${encodeURIComponent(input.session_id)}`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function reviewPaperEntry(input) {
    return apiPost(`/api/v1/downtime/${encodeURIComponent(input.session_id)}/review`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function keepEvidence(input) {
    return apiPost(`/api/v1/evidence` + queryString({ occurred_at: input.occurred_at }), input.csrf, input.body, "application/octet-stream", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readEvidence(input) {
    return apiBlob(`/api/v1/evidence/${encodeURIComponent(input.evidence_id)}`, input.signal);
}
export function rehearsePackage(input) {
    return apiPost(`/api/v1/exercises/package`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, {});
}
export function rehearseShare(input) {
    return apiPost(`/api/v1/exercises/share`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, {});
}
export function listExpenseDetails(input) {
    return apiGet(`/api/v1/expense-details`, input.signal);
}
export function listExpenses(input) {
    return apiGet(`/api/v1/expenses`, input.signal);
}
export function requestExpense(input) {
    return apiPost(`/api/v1/expenses`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideExpense(input) {
    return apiPost(`/api/v1/expenses/${encodeURIComponent(input.expense_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestExpenseReversal(input) {
    return apiPost(`/api/v1/expenses/${encodeURIComponent(input.expense_id)}/reversals`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function listFollowUps(input) {
    return apiGet(`/api/v1/follow-ups`, input.signal);
}
export function planFollowUp(input) {
    return apiPost(`/api/v1/follow-ups/${encodeURIComponent(input.follow_up_id)}/plan`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function resolveFollowUp(input) {
    return apiPost(`/api/v1/follow-ups/${encodeURIComponent(input.follow_up_id)}/resolve`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readGoodsReceipts(input) {
    return apiGet(`/api/v1/goods-receipts`, input.signal);
}
export function receiveGoods(input) {
    return apiPost(`/api/v1/goods-receipts`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function closeHandoverTask(input) {
    return apiPost(`/api/v1/handover-tasks/${encodeURIComponent(input.task_id)}/close`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readHardware(input) {
    return apiGet(`/api/v1/hardware`, input.signal);
}
export function registerHardware(input) {
    return apiPost(`/api/v1/hardware`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function reportFault(input) {
    return apiPost(`/api/v1/hardware/faults`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function acknowledgeFault(input) {
    return apiPost(`/api/v1/hardware/faults/${encodeURIComponent(input.case_id)}/acknowledgement`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function sendReplacement(input) {
    return apiPost(`/api/v1/hardware/faults/${encodeURIComponent(input.case_id)}/replacement`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function settleFaulty(input) {
    return apiPost(`/api/v1/hardware/faults/${encodeURIComponent(input.case_id)}/settlement`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function closeFault(input) {
    return apiPost(`/api/v1/hardware/faults/${encodeURIComponent(input.case_id)}/test`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestHeadOffice(input) {
    return apiPost(`/api/v1/head-office-requests`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function openIncident(input) {
    return apiPost(`/api/v1/incidents`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readIncident(input) {
    return apiGet(`/api/v1/incidents/${encodeURIComponent(input.incident_id)}`, input.signal);
}
export function readKits(input) {
    return apiGet(`/api/v1/kits`, input.signal);
}
export function readLabel(input) {
    return apiGet(`/api/v1/labels/${encodeURIComponent(input.serial)}`, input.signal);
}
export function reprintLabel(input) {
    return apiPost(`/api/v1/labels/${encodeURIComponent(input.serial)}/reprints`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readLoop(input) {
    return apiGet(`/api/v1/loops/${encodeURIComponent(input.loop_id)}`, input.signal);
}
export function renewContact(input) {
    return apiPost(`/api/v1/loops/${encodeURIComponent(input.loop_id)}/contact`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, {});
}
export function recordHold(input) {
    return apiPost(`/api/v1/loops/${encodeURIComponent(input.loop_id)}/holds`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function releaseLoop(input) {
    return apiPost(`/api/v1/loops/${encodeURIComponent(input.loop_id)}/release`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function findLots(input) {
    return apiGet(`/api/v1/lots` + queryString({ code: input.code }), input.signal);
}
export function holdLot(input) {
    return apiPost(`/api/v1/lots/${encodeURIComponent(input.lot_id)}/holds`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function runMetricWeek(input) {
    return apiPost(`/api/v1/metrics/runs`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readMetricRun(input) {
    return apiGet(`/api/v1/metrics/runs/${encodeURIComponent(input.run_id)}`, input.signal);
}
export function readMetricSessions(input) {
    return apiGet(`/api/v1/metrics/runs/${encodeURIComponent(input.run_id)}/sessions` +
        queryString({
            metric: input.metric,
            counted: input.counted,
            cursor: input.cursor,
            limit: input.limit,
        }), input.signal);
}
export function readMetricWeek(input) {
    return apiGet(`/api/v1/metrics/weeks/${encodeURIComponent(input.week_start)}`, input.signal);
}
export function readMonthlyTotals(input) {
    return apiGet(`/api/v1/monthly-totals`, input.signal);
}
export function recordMonthlyTotals(input) {
    return apiPost(`/api/v1/monthly-totals/${encodeURIComponent(input.month)}`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readNames(input) {
    return apiGet(`/api/v1/names`, input.signal);
}
export function readNetwork(input) {
    return apiGet(`/api/v1/network`, input.signal);
}
export function readNetworkCare(input) {
    return apiGet(`/api/v1/network/care`, input.signal);
}
export function findNetworkLot(input) {
    return apiGet(`/api/v1/network/lots` + queryString({ lot_code: input.lot_code }), input.signal);
}
export function readNetworkMoney(input) {
    return apiGet(`/api/v1/network/money`, input.signal);
}
export function readNetworkSupply(input) {
    return apiGet(`/api/v1/network/supply`, input.signal);
}
export function readOpeningCounts(input) {
    return apiGet(`/api/v1/opening-counts`, input.signal);
}
export function recordOpeningCount(input) {
    return apiPost(`/api/v1/opening-counts`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function postOpeningCount(input) {
    return apiPost(`/api/v1/opening-counts/${encodeURIComponent(input.count_id)}/posting`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function signOpeningCount(input) {
    return apiPost(`/api/v1/opening-counts/${encodeURIComponent(input.count_id)}/signature`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readOutages(input) {
    return apiGet(`/api/v1/outages`, input.signal);
}
export function returnAsset(input) {
    return apiPost(`/api/v1/outages/${encodeURIComponent(input.fault_id)}/return`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readPeople(input) {
    return apiGet(`/api/v1/people`, input.signal);
}
export function listPhotos(input) {
    return apiGet(`/api/v1/photos`, input.signal);
}
export function readPhoto(input) {
    return apiPost(`/api/v1/photos` +
        queryString({ kind: input.kind, occurred_at: input.occurred_at }), input.csrf, input.body, "application/octet-stream", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readBillPhoto(input) {
    return apiPost(`/api/v1/photos/evidence`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function reviewPhoto(input) {
    return apiPost(`/api/v1/photos/${encodeURIComponent(input.photo_id)}/review`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readPlace(input) {
    return apiGet(`/api/v1/place`, input.signal);
}
export function requestPlace(input) {
    return apiPost(`/api/v1/place-requests`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decidePlace(input) {
    return apiPost(`/api/v1/place-requests/${encodeURIComponent(input.request_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function changePlaceSettings(input) {
    return apiPost(`/api/v1/place/settings`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function restorePlaceSettings(input) {
    return apiPost(`/api/v1/place/settings/restore`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function askQuestion(input) {
    return apiPost(`/api/v1/questions`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, {});
}
export function readRates(input) {
    return apiGet(`/api/v1/rates`, input.signal);
}
export function requestRate(input) {
    return apiPost(`/api/v1/rates`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideRate(input) {
    return apiPost(`/api/v1/rates/${encodeURIComponent(input.change_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestRateEnd(input) {
    return apiPost(`/api/v1/rates/${encodeURIComponent(input.rate_id)}/end`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestNewPrice(input) {
    return apiPost(`/api/v1/rates/${encodeURIComponent(input.rate_id)}/price`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function recordReading(input) {
    return apiPost(`/api/v1/readings`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readReceipt(input) {
    return apiGet(`/api/v1/receipts/${encodeURIComponent(input.key)}`, input.signal);
}
export function reserveStock(input) {
    return apiPost(`/api/v1/reservations`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function cancelReservation(input) {
    return apiPost(`/api/v1/reservations/${encodeURIComponent(input.reservation_id)}/cancel`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readReusePolicies(input) {
    return apiGet(`/api/v1/reuse-policies`, input.signal);
}
export function requestReusePolicy(input) {
    return apiPost(`/api/v1/reuse-policies`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideReusePolicy(input) {
    return apiPost(`/api/v1/reuse-policies/${encodeURIComponent(input.policy_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function endReusePolicy(input) {
    return apiPost(`/api/v1/reuse-policies/${encodeURIComponent(input.policy_id)}/end`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readRoster(input) {
    return apiGet(`/api/v1/rosters` +
        queryString({
            service_date: input.service_date,
            shift_code: input.shift_code,
            cursor: input.cursor,
            limit: input.limit,
        }), input.signal);
}
export function commitRoster(input) {
    return apiPost(`/api/v1/rosters/commit` +
        queryString({
            source_date: input.source_date,
            occurred_at: input.occurred_at,
        }), input.csrf, input.body, "text/csv", input.signal, {
        "Idempotency-Key": String(input.key),
        "X-Roster-SHA256": String(input.checksum),
    });
}
export function listSchemeFiles(input) {
    return apiGet(`/api/v1/scheme-files`, input.signal);
}
export function sendSchemeFile(input) {
    return apiPost(`/api/v1/scheme-files` + queryString({ occurred_at: input.occurred_at }), input.csrf, input.body, "text/csv", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readSchemeFile(input) {
    return apiGet(`/api/v1/scheme-files/${encodeURIComponent(input.import_id)}`, input.signal);
}
export function readSerial(input) {
    return apiGet(`/api/v1/serials/${encodeURIComponent(input.serial)}`, input.signal);
}
export function discardDialyzer(input) {
    return apiPost(`/api/v1/serials/${encodeURIComponent(input.serial)}/discard`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function recordReleaseTest(input) {
    return apiPost(`/api/v1/serials/${encodeURIComponent(input.serial)}/release-tests`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readSession(input) {
    return apiGet(`/api/v1/sessions/${encodeURIComponent(input.session_id)}`, input.signal);
}
export function readBookingHistory(input) {
    return apiGet(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/bookings`, input.signal);
}
export function submitUseClaim(input) {
    return apiPost(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/claims`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function checkDialyzer(input) {
    return apiGet(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/dialyzer-check` +
        queryString({ serial: input.serial }), input.signal);
}
export function finishSession(input) {
    return apiPost(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/finish`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function replaceDialyzer(input) {
    return apiPost(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/replacements`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function startSession(input) {
    return apiPost(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/start`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function readUse(input) {
    return apiGet(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/use`, input.signal);
}
export function recordUse(input) {
    return apiPost(`/api/v1/sessions/${encodeURIComponent(input.session_id)}/uses`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key), "If-Match": String(input.version) });
}
export function recordShiftCheck(input) {
    return apiPost(`/api/v1/shifts/${encodeURIComponent(input.service_date)}/${encodeURIComponent(input.shift_code)}/checks`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readShift(input) {
    return apiGet(`/api/v1/shifts/${encodeURIComponent(input.service_date)}/${encodeURIComponent(input.shift_code)}/readiness` +
        queryString({ recipe_id: input.recipe_id }), input.signal);
}
export function readShipments(input) {
    return apiGet(`/api/v1/shipments`, input.signal);
}
export function sendShipment(input) {
    return apiPost(`/api/v1/shipments`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function receiveShipment(input) {
    return apiPost(`/api/v1/shipments/${encodeURIComponent(input.transfer_id)}/arrival`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function settleShipment(input) {
    return apiPost(`/api/v1/shipments/${encodeURIComponent(input.transfer_id)}/settlement`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readStations(input) {
    return apiGet(`/api/v1/stations`, input.signal);
}
export function listAdjustments(input) {
    return apiGet(`/api/v1/stock-adjustments` + queryString({ case_id: input.case_id }), input.signal);
}
export function listReversible(input) {
    return apiGet(`/api/v1/stock-adjustments/reversible`, input.signal);
}
export function decideAdjustment(input) {
    return apiPost(`/api/v1/stock-adjustments/${encodeURIComponent(input.adjustment_id)}/decision`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function requestReversal(input) {
    return apiPost(`/api/v1/stock-adjustments/${encodeURIComponent(input.adjustment_id)}/reversals`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readSetAside(input) {
    return apiGet(`/api/v1/stock-aside`, input.signal);
}
export function liftStockHold(input) {
    return apiPost(`/api/v1/stock-holds/${encodeURIComponent(input.hold_id)}/lift`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readStockItems(input) {
    return apiGet(`/api/v1/stock-items`, input.signal);
}
export function addStockItem(input) {
    return apiPost(`/api/v1/stock-items`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readDayPlan(input) {
    return apiGet(`/api/v1/stock-plan` + queryString({ day: input.day }), input.signal);
}
export function readSummary(input) {
    return apiGet(`/api/v1/summaries/${encodeURIComponent(input.run_id)}`, input.signal);
}
export function readSummaryPdf(input) {
    return apiBlob(`/api/v1/summaries/${encodeURIComponent(input.run_id)}/pdf`, input.signal);
}
export function readSupplierReturns(input) {
    return apiGet(`/api/v1/supplier-returns`, input.signal);
}
export function returnGoods(input) {
    return apiPost(`/api/v1/supplier-returns`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readQuarantine(input) {
    return apiGet(`/api/v1/sync/quarantine`, input.signal);
}
export function readTransfers(input) {
    return apiGet(`/api/v1/transfers`, input.signal);
}
export function sendTransfer(input) {
    return apiPost(`/api/v1/transfers`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function receiveTransfer(input) {
    return apiPost(`/api/v1/transfers/${encodeURIComponent(input.transfer_id)}/receive`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readUsageReporting(input) {
    return apiGet(`/api/v1/usage-reporting`, input.signal);
}
export function chooseUsageReporting(input) {
    return apiPost(`/api/v1/usage-reporting`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readVarianceCases(input) {
    return apiGet(`/api/v1/variance-cases` +
        queryString({ cursor: input.cursor, limit: input.limit }), input.signal);
}
export function requestAdjustment(input) {
    return apiPost(`/api/v1/variance-cases/${encodeURIComponent(input.case_id)}/adjustments`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function readWalkIns(input) {
    return apiGet(`/api/v1/walk-ins`, input.signal);
}
export function addWalkIn(input) {
    return apiPost(`/api/v1/walk-ins`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export function decideMatch(input) {
    return apiPost(`/api/v1/walk-ins/bookings/${encodeURIComponent(input.booking_id)}`, input.csrf, JSON.stringify(input.body), "application/json", input.signal, { "Idempotency-Key": String(input.key) });
}
export async function health(base, request = fetch) {
    const response = await request(new URL("/health", base));
    if (!response.ok)
        throw new Error(`HTTP ${response.status}`);
    return response.json();
}
export class ApiFailure extends Error {
    status;
    detail;
    constructor(status, detail = null) {
        super(`HTTP ${status}`);
        this.status = status;
        this.detail = detail;
    }
}
async function failure(response) {
    const detail = await response.json().catch(() => null);
    const known = typeof detail === "object" && detail !== null && "code" in detail;
    if (known && detail.code === "session_changed" && view)
        left();
    return new ApiFailure(response.status, known ? detail : null);
}
// Which session the page shows. Another tab can change it for the whole browser.
let view = "";
let left = () => { };
export function showing(session, changed = () => { }) {
    view = session;
    left = changed;
}
const asked = () => view ? { "x-session-view": view } : {};
function queryString(values) {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(values))
        if (value !== undefined && value !== null)
            query.set(name, String(value));
    return `?${query}`;
}
// While somebody works without a connection, no call may use an older session.
let cut = false;
export function cutOff(value) {
    cut = value;
}
function connected() {
    if (cut)
        throw new TypeError("Working without a connection");
}
export async function apiGet(path, signal, headers = {}) {
    connected();
    const response = await fetch(path, {
        credentials: "same-origin",
        headers: { ...headers, ...asked() },
        signal,
        cache: "no-store",
    });
    if (!response.ok)
        throw await failure(response);
    return response.json();
}
async function apiBlob(path, signal) {
    connected();
    const response = await fetch(path, {
        credentials: "same-origin",
        headers: asked(),
        signal,
        cache: "no-store",
    });
    if (!response.ok)
        throw await failure(response);
    return response.blob();
}
export async function apiPost(path, csrf, body, contentType = "application/json", signal, headers = {}) {
    connected();
    const response = await fetch(path, {
        method: "POST",
        credentials: "same-origin",
        headers: { ...headers, "x-csrf-token": csrf, "content-type": contentType },
        body,
        signal,
        cache: "no-store",
    });
    if (!response.ok)
        throw await failure(response);
    return response.status === 204
        ? undefined
        : response.json();
}
