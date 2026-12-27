import type { Adjustment, VarianceCase } from "../generated/client.ts";
import { amountText } from "../shell/amount.js";

export const REASONS: Record<VarianceCase["reasons"][number], string> = {
  quantity: "The difference is large",
  value: "The estimated value is high",
  repeat_cause: "The same cause came back within 28 days",
  unexplained_repeat: "Another unexplained difference within 28 days",
  missing_cost: "No unit cost, so the value is unknown",
  missing_threshold: "This site has no approved value limit",
};
export const STATES: Record<Adjustment["state"], string> = {
  open: "Waiting for a decision",
  returned: "Returned for another look",
  rejected: "Rejected",
  posted: "Posted to the stock",
};
export const REFUSALS: Record<string, string> = {
  unknown_lot: "This lot is not here, or belongs to another item.",
  currency_mismatch: "The cost is not in this site's currency.",
  already_requested: "Somebody asked for this already. Look at it again.",
  already_decided: "Somebody else decided first. Look at it again.",
  superseded: "A newer count or correction exists. Use that one.",
  late_movement:
    "A movement from before the count arrived later and may explain the difference. Count again.",
  not_reversible: "This cannot be reversed.",
  not_independent:
    "Somebody else has to decide. You counted, asked, or can act for that person.",
  not_now: "The clock of this device is wrong.",
  step_up_required: "The second factor is missing or too old. Decide again.",
};

/** 1234.5 becomes 123450. Null means that the text is not an amount. */
export function toMinor(text: string): number | null {
  const parts = /^(\d{1,9})(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!parts) return null;
  return Number(parts[1]! + (parts[2] ?? "").padEnd(2, "0"));
}
/** Never a zero for an unknown value. Amounts stay text, so nothing is rounded. */
export function toAmount(
  minor: string | null,
  currency: string | null,
): string {
  if (minor === null || !currency) return "unknown value";
  const [whole = "0", rest = ""] = minor.split(".");
  // A value can have a part of the smallest unit. A plus says that there is more.
  const shown = amountText(whole, currency);
  return /[1-9]/.test(rest) ? shown.replace(" ", "+ ") : shown;
}
