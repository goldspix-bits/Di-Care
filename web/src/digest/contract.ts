import type { MetricValue, Source, Workload } from "../generated/client.ts";

// The document uses the same words.
export const METRICS: Record<MetricValue["metric"], string> = {
  verified_coverage: "Every dialyzer scanned",
  unverified_capture: "Dialyzer recorded without a scan",
  no_recorded_use: "No dialyzer recorded",
};
export const SOURCES: Record<Source["kind"], string> = {
  roster: "Roster",
  sessions: "Sessions",
  uses: "Dialyzer uses",
  readings: "Readings",
  billing: "Billing comparisons",
};
const HUNDREDTHS = new Set(["EUR", "GBP", "INR", "USD"]);

/** An unknown figure is never shown as zero, and no share comes without counts. */
export function share(value: MetricValue): string {
  const { numerator, denominator } = value;
  if (numerator === null || denominator === null)
    return "Unknown. No roster or care is known for this week.";
  if (denominator === 0)
    return "No delivered sessions, so there is no percentage.";
  return `${numerator} of ${denominator} (${((100 * numerator) / denominator).toFixed(1)}%)`;
}
/** Amounts stay text, so nothing is rounded. */
export function money(
  minor: string | number | null,
  currency: string | null,
): string {
  if (minor === null || !currency) return "unknown";
  const [whole = "0", rest = ""] = String(minor).split(".");
  if (!HUNDREDTHS.has(currency) || /[1-9]/.test(rest))
    return `${currency} ${minor} in its smallest unit`;
  const digits = whole.padStart(3, "0");
  return `${currency} ${digits.slice(0, -2)}.${digits.slice(-2)}`;
}
export function workload(load: Workload): string {
  return `${load.open} open, ${load.past_due} past due`;
}
