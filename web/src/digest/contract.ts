import { documentAmount } from "../shell/amount.js";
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
/** An unknown figure is never shown as zero, and no share comes without counts. */
export function share(value: MetricValue): string {
  const { numerator, denominator } = value;
  if (numerator === null || denominator === null)
    return "Unknown. No roster or care is known for this week.";
  if (denominator === 0)
    return "No delivered sessions, so there is no percentage.";
  // An exact half goes to the even digit, as in the document.
  const tenths = Math.floor((1000 * numerator) / denominator);
  const rest = 2 * (1000 * numerator - tenths * denominator);
  const up =
    rest > denominator || (rest === denominator && tenths % 2 === 1) ? 1 : 0;
  return `${numerator} of ${denominator} (${((tenths + up) / 10).toFixed(1)}%)`;
}
/** Amounts stay text, so nothing is rounded. */
export function money(
  minor: string | number | null,
  currency: string | null,
): string {
  if (minor === null || !currency) return "unknown";
  return documentAmount(minor, currency);
}
export function workload(load: Workload): string {
  return `${load.open} open, ${load.past_due} past due`;
}
