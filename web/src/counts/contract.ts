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
 * Formats an integer minor-unit string without ever converting to floating point.
 * Always framed as an estimate, never as a realised loss or saving.
 */
export function formatMinorEstimate(
  minor: string | null,
  currency: string | null,
): string {
  if (minor === null || !currency) {
    return "Estimated exposure: unknown (missing cost)";
  }
  const trimmed = minor.trim();
  if (!/^-?\d+$/.test(trimmed)) {
    return `Estimated exposure: ${trimmed} ${currency} (minor units)`;
  }
  const negative = trimmed.startsWith("-");
  const digits = negative ? trimmed.slice(1) : trimmed;
  const padded = digits.padStart(3, "0");
  const whole = padded.slice(0, -2);
  const frac = padded.slice(-2);
  return `Estimated exposure: ${negative ? "-" : ""}${whole}.${frac} ${currency}`;
}

export function formatLateMovementsBanner(
  lateMovements: number,
): string | null {
  if (lateMovements <= 0) return null;
  return `${lateMovements} movement${lateMovements === 1 ? "" : "s"} recorded after this count — count again to include.`;
}

export function isValidObservedQuantity(raw: string): boolean {
  return /^\d+(\.\d+)?$/.test(raw.trim());
}

export function formatCountError(err: unknown): {
  message: string;
  retryable: "same_key" | "refresh" | "never";
  code: string | null;
} {
  if (isApiFailureLike(err)) {
    const detail: ApiError | null = err.detail ?? null;
    const code = detail?.code ?? null;
    if (code === "unknown_lot") {
      const fields = detail?.fields?.join(", ") || "line";
      return {
        message: `Unknown lot or mismatched item (${fields}).`,
        retryable: "never",
        code,
      };
    }
    if (code === "currency_mismatch") {
      return {
        message: "Unit cost currency does not match this site's currency.",
        retryable: "never",
        code,
      };
    }
    if (code === "time_in_future") {
      return {
        message: "Count cutoff time cannot be in the future.",
        retryable: "never",
        code,
      };
    }
    if (code === "invalid_cursor") {
      return {
        message: "Case list cursor expired — reloading from first page.",
        retryable: "refresh",
        code,
      };
    }
    if (code === "command_conflict") {
      return {
        message:
          "Idempotency key conflicted with a different count submission.",
        retryable: "never",
        code,
      };
    }
    if (err.status === 403 || err.status === 404) {
      return {
        message:
          err.status === 403
            ? "Permission denied in current scope."
            : "Count or resource not found in current scope.",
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
