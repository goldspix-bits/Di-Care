import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { RosterOperations } from "./types.ts";

const { mountRoster } = await import("./roster.ts");

const booked = (id: string, day: string, state: string) => ({
  session_id: id,
  booking_id: `booking-${id}`,
  source_booking_id: `B-${id}`,
  patient_ref: "PT-1",
  service_date: day,
  shift_code: "AM",
  booked_service: "HD",
  payer_code: "self",
  state,
  version: 1,
  reason: null,
  disposition: null,
});

async function setup(readHistory: () => Promise<unknown>) {
  const { root, page } = createPage();
  const asked: unknown[] = [];
  mountRoster(root, {
    initialServiceDate: "2026-12-03",
    initialSessionId: "2",
    readStations: async () => ({ stations: [] }),
    readRoster: async () => ({
      counts: {},
      sessions: [booked("2", "2026-12-03", "draft")],
      next_cursor: null,
    }),
    readHistory: (input: unknown) => {
      asked.push(input);
      return readHistory();
    },
  } as unknown as RosterOperations);
  await settle();
  await settle();
  return { asked, page };
}

test("a moved booking shows the original and why it was moved", async () => {
  const { asked, page } = await setup(async () => ({
    bookings: [
      booked("1", "2026-12-01", "missed"),
      booked("2", "2026-12-03", "draft"),
    ],
    moves: [
      {
        from_session_id: "1",
        to_session_id: "2",
        incident_reason: "loop_down",
        reason: "agreed_by_phone",
        decided_at: "2026-12-01T09:00:00Z",
      },
    ],
  }));
  assert.deepEqual(asked, [{ session_id: "2" }]);
  assert.ok(page.querySelector('[data-roster-history="2"]') as FakeElement);
  assert.match(
    page.textContent,
    /2026-12-01, AM: B-1, missed\. The original booking\./,
  );
  assert.match(page.textContent, /B-2, draft\. Agreed .*because: Loop down\./);
});

test("a booking that never moved shows nothing, and a failure is said", async () => {
  const still = await setup(async () => ({ bookings: [{}], moves: [] }));
  assert.doesNotMatch(still.page.textContent, /was moved/);
  const failed = await setup(() => Promise.reject(new Error("offline")));
  assert.match(failed.page.textContent, /was moved is not known now/);
  assert.equal(failed.asked.length, 1);
});
