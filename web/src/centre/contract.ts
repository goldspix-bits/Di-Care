import type { LoopView, ShiftReadiness } from "../generated/client.ts";

type Gap = ShiftReadiness["gaps"][number];

export const READINESS: Record<LoopView["readiness"], string> = {
  released: "Released",
  held: "On hold",
  stale: "Release has ended, or a check is not in order",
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
  release_unknown:
    "A water loop has no valid release, or a check is not in order.",
  readings_missing: "A reading is missing or too old.",
};
export const REVIEWS = {
  wrong_unit: "the unit differs from the meter's",
  counter_reset: "the counter shows less than before",
  future: "its time is in the future",
} as const;

export const REFUSALS: Record<string, string> = {
  evidence_incomplete:
    "A check has no acceptable reading. When this page shows the stop, read the meters again and enter them by hand.",
  not_independent:
    "You took one of these readings or reported the hold, so somebody else has to decide.",
  stale_version: "The loop has changed. Look at it again.",
  stale_policy: "The limits have changed. Look at the readings again.",
  readings_unsent:
    "A water reading may wait on this tablet. The person who took it has to sign in here, send it and settle any problem with it before a release.",
  no_room:
    "This browser has no room to keep this reading if it gets lost, so nobody has it. Use another tablet or paper. If the value is above the limit, follow the procedure for unsafe water now.",
  settled_meanwhile:
    "Somebody settled this reading in the meantime, so it was not sent again. Read the meter again.",
  policy_missing: "This site has not approved a release policy.",
  step_up_required: "The second factor is missing or too old. Decide again.",
  release_unknown: "The device that writes for this loop is out of contact.",
  unknown_meter: "No meter with this identifier exists here.",
  unknown_station: "No station with this identifier exists here.",
  owner_required:
    "Something new is missing and needs an owner. Look at the list again.",
  stale_check: "Somebody else saved this shift first. Look at it again.",
  recipe_superseded:
    "The kit has a newer revision. Change to it, look at the numbers again, and hand over then.",
  gap_open: "This closes by itself when it is no longer missing.",
  clinical_only: "Only the care team can close this.",
};
