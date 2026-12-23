import type { LoopView, ShiftReadiness } from "../generated/client.ts";

type Gap = ShiftReadiness["gaps"][number];

export const READINESS: Record<LoopView["readiness"], string> = {
  released: "Released",
  held: "On hold",
  stale: "Release has ended",
  unknown: "Unknown",
};
export const GAPS: Record<Gap, string> = {
  roster_missing: "No roster was imported for this shift.",
  stations_short: "There are fewer working stations than bookings.",
  kits_short: "There are fewer kits than bookings.",
  kits_unknown: "Nobody knows how many kits there are.",
  staff_short: "There are fewer staff than needed.",
  staff_unknown: "Nobody entered the staff numbers.",
  release_blocked: "A water loop is on hold.",
  release_unknown: "A water loop has no valid release.",
  readings_missing: "A reading is missing or too old.",
};
export const REVIEWS = {
  wrong_unit: "the unit differs from the meter's",
  counter_reset: "the counter shows less than before",
  future: "its time is in the future",
} as const;

const REFUSALS: Record<string, string> = {
  unknown_meter: "No meter with this identifier exists here.",
  unknown_station: "No station with this identifier exists here.",
  unknown_owner: "This owner does not work here.",
  due_in_past: "The due time has passed. Choose a later one.",
  owner_required:
    "Something new is missing and needs an owner. Look at the list again.",
  stale_check: "Somebody else saved this shift first. Look at it again.",
  gap_open: "This closes by itself when it is no longer missing.",
  clinical_only: "Only the care team can close this.",
  time_in_future: "The time is in the future. Check the clock of this device.",
  command_conflict: "This request was already used for something else.",
  invalid_request: "Check what you entered.",
  not_found: "This no longer exists here. Look at the list again.",
};

/** Null means that no answer settled it. The same request has to be sent again. */
export function refusal(error: unknown): string | null {
  const { status, detail } = (error ?? {}) as {
    status?: unknown;
    detail?: { code?: string } | null;
  };
  if (typeof status !== "number" || status >= 500) return null;
  if (status === 401) return "Your session ended. Sign in again.";
  const known = REFUSALS[detail?.code ?? ""];
  if (known) return known;
  if (status === 403) return "You may not do this here.";
  return `This was refused (${detail?.code ?? status}).`;
}

/** 60.500000 is shown as 60.5. No digit that counts is lost. */
export function plain(value: string): string {
  return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
}

/** Reasons are short codes, so "Pump leaks" becomes pump_leaks. */
export function toCode(text: string): string {
  const words = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+/, "");
  return (/^[0-9]/.test(words) ? `nr_${words}` : words)
    .slice(0, 64)
    .replace(/_+$/, "");
}
export function fromCode(code: string): string {
  const text = code.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
