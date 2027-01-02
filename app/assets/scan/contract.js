function isApiFailureLike(value) {
    if (typeof value !== "object" || value === null)
        return false;
    return ("status" in value &&
        typeof value.status === "number");
}
/** A reason as the server accepts it: a letter first, and 64 characters at most. */
export function normalizeCode(raw) {
    return raw
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_]+/g, "_")
        .replace(/^_+/, "")
        .replace(/^(?=[0-9])/, "reason_")
        .slice(0, 64)
        .replace(/_+$/, "");
}
export function isByoComplete(check) {
    return check.serial_matches && check.model_matches && check.not_expired;
}
export function serialHardStopReason(serial) {
    if (serial.detail === "UNTESTED" && !serial.in_use) {
        return "This dialyzer was used and is not released yet. It needs its test after the cleaning.";
    }
    if (serial.sent_away)
        return "This dialyzer was sent to another place.";
    if (serial.state !== "AVAILABLE" && serial.detail !== "UNTESTED") {
        return `Serial is ${serial.detail ?? serial.state} — cannot be used.`;
    }
    if (serial.in_use) {
        return "Serial is currently in use by another running session.";
    }
    // Staff read the label of what a patient brings.
    if (serial.owner !== "BYO" && serial.expiry === null) {
        return "No expiry date is on record for this dialyzer, so it cannot be used.";
    }
    if (serial.uses >= serial.max_uses) {
        return `Uses exhausted (${serial.uses}/${serial.max_uses}) — cannot be used again.`;
    }
    return null;
}
/** What the state in stock does not say. The server still decides about each use. */
export function labelNote(serial, today) {
    const { owner, expiry, patient_id } = serial;
    // Staff read the label of what a patient brings.
    if (owner !== "BYO" && expiry && expiry < today)
        return `It expired on ${expiry}. Do not use it.`;
    const whose = patient_id
        ? "It belongs to one patient. Compare the name"
        : "Compare the patient";
    return `${whose} and the expiry date${expiry ? ` (${expiry})` : ""} with its label. The server checks them only when you record.`;
}
/** Another look at the stock changes nothing about these. */
export const REFUSED_FOR_GOOD = new Set([
    "wrong_patient",
    "uses_exhausted",
    "reuse_not_approved",
    "lot_expired",
    "lot_expiry_unknown",
]);
/** These can end, but a copy from before says nothing about that. */
export const REFUSED_FOR_NOW = new Set([
    "serial_unavailable",
    "serial_in_use",
    "release_missing",
]);
/** True if the stock itself is not as this tablet knew it. */
export const refusedDialyzer = ({ code, fields, }) => code !== "wrong_patient" &&
    fields.includes("serial") &&
    (REFUSED_FOR_GOOD.has(code) || REFUSED_FOR_NOW.has(code));
const HARD_STOP_CODES = new Set([
    "wrong_patient",
    "uses_exhausted",
    "serial_unavailable",
    "release_missing",
    "reuse_not_approved",
    "serial_in_use",
    "lot_expired",
    "lot_expiry_unknown",
    "use_already_recorded",
    "session_not_started",
    "session_not_delivered",
]);
export function formatStockError(err) {
    const fields = isApiFailureLike(err) ? (err.detail?.fields ?? []) : [];
    return { ...describe(err), fields };
}
function describe(err) {
    if (err?.notKept)
        return {
            message: "Nobody answered, and it was not saved on this tablet: another window recorded a dialyzer for this treatment, this time is before the start or after the end of the treatment, something in it can have expired, or this dialyzer was used or changed since you looked it up. The request may still have arrived. Send it again once there is a connection, and write it on paper until then.",
            retryable: "same_key",
            code: null,
            hardStop: false,
        };
    if (isApiFailureLike(err)) {
        const detail = err.detail ?? null;
        const code = detail?.code ?? null;
        if (code === "not_on_tablet") {
            return {
                message: "No connection, and this tablet does not know this code. It may be new, used up or on hold. Use another one, or paper.",
                retryable: "never",
                code,
                hardStop: false,
            };
        }
        if (code === "wrong_patient") {
            return {
                message: "HARD STOP: Dialyzer belongs to another patient. Take a different unit.",
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "lot_expired" || code === "lot_expiry_unknown") {
            const fields = detail?.fields?.join(", ") || "serial or lot";
            return {
                message: `HARD STOP: ${code} (${fields}). Do not retry this unit/lot.`,
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "uses_exhausted" || code === "serial_unavailable") {
            return {
                message: `HARD STOP: ${code}. This unit may not be used again.`,
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "release_missing" || code === "reuse_not_approved") {
            return {
                message: code === "release_missing"
                    ? "HARD STOP: This dialyzer was used and its test after the cleaning is missing. Take a different unit."
                    : "HARD STOP: The reuse of this dialyzer is not approved. Take a different unit.",
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "serial_in_use") {
            return {
                message: "HARD STOP: Another running session currently holds this unit.",
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "same_dialyzer") {
            return {
                message: "This dialyzer is on record already. If it is the new one, compare the supplies that were recorded with it, and tell your manager if one that you opened is missing. If not, scan the new one.",
                retryable: "never",
                code,
                hardStop: false,
            };
        }
        if (code === "dialyzer_changed") {
            return {
                message: "Another dialyzer was recorded meanwhile, so nothing was saved. Look at the one on record. If it has to be replaced as well, begin again.",
                retryable: "refresh",
                code,
                hardStop: false,
            };
        }
        if (code === "use_already_recorded") {
            return {
                message: "A dialyzer use is already recorded for this session. Loading recorded use…",
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (code === "serial_changed" || code === "stale_version") {
            return {
                message: `${code}: Refresh serial and session versions before submitting.`,
                retryable: "refresh",
                code,
                hardStop: false,
            };
        }
        if (code === "byo_check_required" || code === "byo_check_not_applicable") {
            return {
                message: `BYO verification mismatch (${code}). Check serial owner.`,
                retryable: "never",
                code,
                hardStop: false,
            };
        }
        if (code === "substitution_required" ||
            code === "invalid_substitution" ||
            code === "serial_required" ||
            code === "unknown_serial" ||
            code === "unknown_lot" ||
            code === "unknown_recipe" ||
            code === "after_session_end" ||
            code === "reversed_times" ||
            code === "time_in_future") {
            return {
                message: `Validation failed (${code}).`,
                retryable: "never",
                code,
                hardStop: false,
            };
        }
        if (code && HARD_STOP_CODES.has(code)) {
            return {
                message: `HARD STOP: ${code}.`,
                retryable: "never",
                code,
                hardStop: true,
            };
        }
        if (err.status === 403 || err.status === 404) {
            return {
                message: err.status === 403
                    ? "Permission denied in current scope."
                    : "Not found in current scope.",
                retryable: "never",
                code,
                hardStop: false,
            };
        }
        return {
            message: code
                ? `Request failed (${err.status}: ${code}).`
                : `Request failed (HTTP ${err.status}).`,
            retryable: detail?.retry === "after_refresh"
                ? "refresh"
                : detail?.retry === "never" && err.status < 500
                    ? "never"
                    : "same_key",
            code,
            hardStop: false,
        };
    }
    const msg = err instanceof Error ? err.message : "Network timeout";
    return {
        message: `${msg}. Retry with the same Idempotency-Key or check receipt.`,
        retryable: "same_key",
        code: null,
        hardStop: false,
    };
}
