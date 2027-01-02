function isApiFailureLike(value) {
    if (typeof value !== "object" || value === null)
        return false;
    return ("status" in value &&
        typeof value.status === "number");
}
function isRecord(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}
function isString(value) {
    return typeof value === "string";
}
function isNullableString(value) {
    return value === null || typeof value === "string";
}
function isNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
}
function isBookingKey(value) {
    if (!isRecord(value))
        return false;
    return (isString(value.operator_id) &&
        isString(value.site_id) &&
        isNullableString(value.entity_id) &&
        isString(value.source) &&
        isString(value.source_booking_id));
}
function isBooking(value) {
    if (!isRecord(value))
        return false;
    return (isNumber(value.line) &&
        isBookingKey(value.key) &&
        isString(value.service_date) &&
        isString(value.shift_code) &&
        isString(value.patient_ref) &&
        isString(value.booked_service) &&
        isString(value.payer_code));
}
function isRowError(value) {
    if (!isRecord(value))
        return false;
    if (!isNumber(value.line) || !isString(value.code))
        return false;
    return (value.field === undefined ||
        value.field === null ||
        typeof value.field === "string");
}
function isLastImport(value) {
    if (!isRecord(value))
        return false;
    return (isString(value.id) &&
        isString(value.source_date) &&
        isString(value.received_at) &&
        isString(value.checksum));
}
function isPreview(value) {
    if (!isRecord(value))
        return false;
    return (isString(value.source) &&
        isString(value.checksum) &&
        isNumber(value.expected) &&
        Array.isArray(value.accepted) &&
        value.accepted.every(isBooking) &&
        Array.isArray(value.duplicates) &&
        value.duplicates.every(isNumber) &&
        Array.isArray(value.rejected) &&
        value.rejected.every(isRowError));
}
export function parseScopedPreview(value) {
    if (!isRecord(value)) {
        throw new Error("Invalid roster preview response");
    }
    if (!isPreview(value.preview)) {
        throw new Error("Invalid roster preview payload");
    }
    if (value.last_good_import !== null &&
        !isLastImport(value.last_good_import)) {
        throw new Error("Invalid last_good_import metadata");
    }
    return {
        preview: value.preview,
        last_good_import: value.last_good_import,
    };
}
export function normalizeReasonCode(raw) {
    return raw
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_]+/g, "_")
        .replace(/^_+|_+$/g, "");
}
export function isLoopReleased(readiness) {
    return readiness === "released";
}
export function formatApiFailure(err) {
    if (isApiFailureLike(err)) {
        const detail = err.detail ?? null;
        const code = detail?.code ?? null;
        if (code === "station_out_of_service") {
            return {
                message: "This station has a fault. Choose another one.",
                retryable: "never",
                code,
            };
        }
        if (code === "release_held") {
            return {
                message: "Loop is held — start blocked (do not retry automatically).",
                retryable: "never",
                code,
            };
        }
        if (code === "release_unknown") {
            return {
                message: "Loop release state is unknown — start blocked (do not retry automatically).",
                retryable: "never",
                code,
            };
        }
        if (code === "use_after_end") {
            return {
                message: "A dialyzer that is saved on this tablet was used after this end. Compare both times, and enter when the treatment really ended.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "store_unread") {
            return {
                message: "This tablet cannot read or save everything it needs, so nobody can see if a dialyzer waits here that was used after this end. Load the page again, or end the treatment on another tablet and tell your manager.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "readings_unsent") {
            return {
                message: "A water reading may wait on this tablet. The person who took it has to sign in here, send it and settle any problem with it before a start.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "release_stale") {
            return {
                message: "The loop release has ended, or a water check is old, missing, unusable or above the limit. Look at Centre, then refresh stations.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "stale_version") {
            return {
                message: "Session changed elsewhere — refresh roster and retry.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "session_ended" || code === "transition_not_allowed") {
            return {
                message: `Action not allowed for current session state (${code}) — refresh roster.`,
                retryable: "refresh",
                code,
            };
        }
        if (code === "command_conflict") {
            return {
                message: "Idempotency key conflicted with a different request — review before retrying.",
                retryable: "never",
                code,
            };
        }
        if (code === "roster_rejected") {
            const fields = detail?.fields?.join(", ") || "invalid rows";
            return {
                message: `Roster commit rejected (${fields}). Preview the CSV for details.`,
                retryable: "never",
                code,
            };
        }
        if (code === "reversed_times" || code === "time_in_future") {
            return {
                message: `Invalid timestamp (${code}). Check occurrence time.`,
                retryable: "never",
                code,
            };
        }
        if (code === "unknown_lot") {
            return {
                message: "Opened supply lot was not found in this scope.",
                retryable: "never",
                code,
            };
        }
        if (code === "before_recorded_use") {
            return {
                message: "The dialyzer was recorded at a later time than this. Look at the clock of this device, then try again.",
                retryable: "never",
                code,
            };
        }
        if (err.status === 403 || err.status === 404) {
            return {
                message: err.status === 403
                    ? "Permission denied for this action in the current scope."
                    : "Resource not found in the current scope.",
                retryable: "never",
                code,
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
        };
    }
    const msg = err instanceof Error ? err.message : "Request failed";
    return {
        message: `${msg}. Retry with the same Idempotency-Key or check receipt.`,
        retryable: "same_key",
        code: null,
    };
}
