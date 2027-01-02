import { amountText } from "../shell/amount.js";
export const STATES = {
    mismatch: "Differs",
    overdue: "Invoice overdue",
    unavailable: "Cannot be compared",
    pending: "Waiting for an invoice",
    matched: "Agrees",
};
export const REASONS = {
    not_delivered: "An invoice exists, but the session was not delivered.",
    not_finished: "The session has not ended.",
    multiple_invoices: "Two invoice lines name this session.",
    invoice_ownership: "The invoiced kind of dialyzer differs from the scan.",
    invoice_code: "The invoiced service code differs.",
    invoice_date: "The invoiced date differs.",
    invoice_amount: "The invoiced amount differs.",
    invoice_currency: "The invoice is in another currency.",
    missing_scan: "No dialyzer scan was accepted.",
    missing_terms: "No billing terms cover this service.",
    missing_rate: "No approved rate covers this service and date.",
    missing_invoice_ownership: "The invoice does not say whose dialyzer it was.",
    missing_amount: "The invoice has no amount.",
    missing_currency: "The invoice has no currency.",
};
export const NOTES = {
    booking_date: "The booking was for another day. That alone needs no correction.",
};
export const REPLACED = "The dialyzer was replaced during the session. This compares the first one.";
function isApiFailureLike(value) {
    if (typeof value !== "object" || value === null)
        return false;
    return ("status" in value &&
        typeof value.status === "number");
}
/** An unknown amount is never shown as zero. */
export function formatAmountOrUnknown(minor, currency) {
    if (minor === null || !currency)
        return "Unknown";
    return amountText(minor, currency);
}
export function formatBillingError(err) {
    if (isApiFailureLike(err)) {
        const detail = err.detail ?? null;
        const code = detail?.code ?? null;
        if (code === "unknown_booking") {
            return {
                message: "No booking with this reference exists here.",
                retryable: "never",
                code,
            };
        }
        if (code === "changed_while_read") {
            return {
                message: "The list changed while it was read. Refresh it.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "revision_conflict") {
            return {
                message: "This invoice line revision already exists with different content.",
                retryable: "never",
                code,
            };
        }
        if (code === "invoice_moved") {
            return {
                message: "This invoice line already belongs to a different session.",
                retryable: "never",
                code,
            };
        }
        if (code === "entity_required") {
            return {
                message: "Select a site context with a billing entity.",
                retryable: "never",
                code,
            };
        }
        if (code === "invalid_cursor") {
            return {
                message: "The list changed. Refresh it.",
                retryable: "refresh",
                code,
            };
        }
        if (code === "time_in_future") {
            return {
                message: "The time is in the future. Check the clock of this computer.",
                retryable: "never",
                code,
            };
        }
        if (code === "command_conflict") {
            return {
                message: "This request was already used for something else. Start again.",
                retryable: "never",
                code,
            };
        }
        if (err.status === 403 || err.status === 404) {
            return {
                message: err.status === 403
                    ? "You have no access to billing here."
                    : "This booking has no billing review here.",
                retryable: "never",
                code,
            };
        }
        return {
            message: code
                ? `Request failed (${err.status}: ${code}).`
                : `Request failed (HTTP ${err.status}).`,
            retryable: detail?.retry === "after_refresh" ? "refresh" : "same_key",
            code,
        };
    }
    return {
        message: "No answer arrived. Try again.",
        retryable: "same_key",
        code: null,
    };
}
