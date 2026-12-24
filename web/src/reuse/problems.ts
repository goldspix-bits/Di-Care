import type { DialyzerCheck } from "../generated/client.ts";

const PROBLEMS: Record<string, string> = {
  wrong_patient: "It belongs to another patient. Take a different one.",
  uses_exhausted: "It was used as often as allowed. Take a different one.",
  serial_unavailable: "It is on hold or discarded. Take a different one.",
  serial_in_use: "It is in use in a running session.",
  release_missing:
    "It was used and has no passed test after the cleaning. Take a different one.",
  reuse_not_approved: "Its reuse is not approved. Take a different one.",
  lot_expired: "It has expired. Take a different one.",
  lot_expiry_unknown: "Its expiry date is unknown. Take a different one.",
};

/** What to tell the person who is about to use this dialyzer. */
export function sayCheck({ serial, problem }: DialyzerCheck): string {
  if (problem !== null)
    return `Do not use ${serial.serial}. ${PROBLEMS[problem] ?? `Reason: ${problem}.`}`;
  const use = serial.uses
    ? `use ${serial.uses + 1} of ${serial.max_uses}`
    : "new";
  const own =
    serial.owner === "BYO"
      ? " It is the patient's own. Compare its serial, model and expiry by eye."
      : "";
  return `${serial.serial} fits this patient (${use}).${own} Scan it again after the start, so that its use is recorded.`;
}
