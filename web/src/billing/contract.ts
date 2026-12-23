import type { ApiError } from "../generated/client.ts";

function isApiFailureLike(
  value: unknown,
): value is { status: number; detail: ApiError | null } {
  if (typeof value !== "object" || value === null) return false;
  return (
    "status" in value &&
    typeof (value as { status?: unknown }).status === "number"
  );
}

/**
 * Formats integer minor-unit amounts without floating-point arithmetic.
 * Null amounts are always rendered as "Unknown", never as zero.
 */
export function formatAmountOrUnknown(
  minor: number | null,
  currency: string | null,
): string {
  if (minor === null || !currency) return "Unknown";
  if (!Number.isSafeInteger(minor)) return `${String(minor)} ${currency}`;
  const negative = minor < 0;
  const digits = String(Math.abs(minor)).padStart(3, "0");
  return `${negative ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)} ${currency}`;
}

export function formatBillingError(err: unknown): {
  message: string;
  retryable: "same_key" | "refresh" | "never";
  code: string | null;
} {
  if (isApiFailureLike(err)) {
    const detail: ApiError | null = err.detail ?? null;
    const code = detail?.code ?? null;
    if (code === "unknown_booking") {
      return {
        message: "Unknown booking reference in this billing scope.",
        retryable: "never",
        code,
      };
    }
    if (code === "revision_conflict") {
      return {
        message:
          "This invoice line revision already exists with different content.",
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
        message: "Review cursor expired — reloading from first page.",
        retryable: "refresh",
        code,
      };
    }
    if (code === "time_in_future") {
      return {
        message: "Occurrence timestamp cannot be in the future.",
        retryable: "never",
        code,
      };
    }
    if (code === "command_conflict") {
      return {
        message: "Idempotency key conflicted with a different billing request.",
        retryable: "never",
        code,
      };
    }
    if (err.status === 403 || err.status === 404) {
      return {
        message:
          err.status === 403
            ? "Permission denied — billing role required in this scope."
            : "Billing review not found in current scope.",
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
  const msg = err instanceof Error ? err.message : "Network timeout";
  return {
    message: `${msg}. Retry with the same Idempotency-Key.`,
    retryable: "same_key",
    code: null,
  };
}
