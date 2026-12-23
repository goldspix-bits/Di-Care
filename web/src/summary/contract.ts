import type { MetricValue } from "../generated/client.ts";

/**
 * Formats a MetricValue without ever turning null or zero denominator into 0%.
 */
export function formatMetricValue(v: MetricValue): string {
  if (v.numerator === null || v.denominator === null || v.denominator === 0) {
    const reason = v.unknown_reason ?? "unavailable";
    return `Unknown (${reason})`;
  }
  return `${v.numerator} / ${v.denominator}`;
}

export function formatMinorEstimate(
  minor: string | null,
  currency: string | null,
): string {
  if (minor === null || !currency) {
    return "Unknown (no cost)";
  }
  const trimmed = minor.trim();
  if (!/^-?\d+$/.test(trimmed)) return `${trimmed} ${currency}`;
  const negative = trimmed.startsWith("-");
  const digits = negative ? trimmed.slice(1) : trimmed;
  const padded = digits.padStart(3, "0");
  return `${negative ? "-" : ""}${padded.slice(0, -2)}.${padded.slice(-2)} ${currency} (estimate)`;
}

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

export function formatSummaryError(err: unknown): string {
  if (typeof err === "object" && err !== null && "status" in err) {
    const status = (err as { status: number }).status;
    if (status === 401)
      return "Session expired — sign in to view this summary.";
    if (status === 403)
      return "Permission denied — manager role with summary.read required.";
    if (status === 404) return "Summary run not found in this scope.";
    if (status === 503)
      return "Authorization policy unavailable — retry later.";
    return `Unable to load summary (HTTP ${status}).`;
  }
  return err instanceof Error ? err.message : "Unable to load summary.";
}
