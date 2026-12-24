import assert from "node:assert/strict";
import test from "node:test";
import type { WalkIns } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { mountWalkIns } = await import("./walkins.ts");
const AT = "2026-12-24T08:00:00.000Z";
const walkIn = {
  session_id: "s1",
  source_booking_id: "WALK-IN-1",
  service_date: "2026-12-24",
  shift_code: "AM",
  patient_ref: "P-1",
  state: "started",
  reason: "transferred_today",
  recorded_at: AT,
  recorded_by: "me",
  linked_booking: null,
};
const view: WalkIns = {
  today: "2026-12-24",
  walk_ins: [walkIn],
  waiting: [
    {
      booking_id: "b1",
      source_booking_id: "BK-7",
      shift_code: "PM",
      booked_service: "HD",
      payer_code: "PAYER",
      walk_in: walkIn,
    },
  ],
  shifts: ["AM", "PM"],
  services: ["HD"],
  payers: ["PAYER"],
};

async function setup(found: WalkIns = view) {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  mountWalkIns(root, {
    me: "me",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => found,
    add: async (input) => {
      sent.push(input);
      return {
        receipt: { event_id: "e", accepted_at: AT },
        session_id: "s2",
        source_booking_id: "WALK-IN-2",
      };
    },
    decide: async (input) => sent.push(input),
  });
  await settle();
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  const fill = (name: string, value: string) => {
    const node = at(`[data-field-${name}]`)!;
    node.value = value;
    node.dispatchEvent({ type: "input" });
    node.dispatchEvent({ type: "change" });
  };
  return { at, click, fill, sent, text: () => page.textContent ?? "" };
}

test("a walk-in needs every field and goes on the roster", async () => {
  const page = await setup();
  page.fill("patient", " P-2 ");
  await page.click("[data-add]");
  assert.equal(page.sent.length, 0);
  page.fill("shift", "PM");
  page.fill("service", "HD");
  page.fill("payer", "PAYER");
  page.fill("reason", "Transferred today");
  await page.click("[data-add]");
  assert.deepEqual(page.sent, [
    {
      key: "key",
      body: {
        recorded_at: AT,
        service_date: "2026-12-24",
        shift_code: "PM",
        patient_ref: "P-2",
        booked_service: "HD",
        payer_code: "PAYER",
        reason: "transferred_today",
      },
    },
  ]);
  assert.match(page.text(), /WALK-IN-2 is on the roster now/);
});

test("a late booking waits until somebody says what it is", async () => {
  const page = await setup();
  assert.match(page.text(), /not on the roster until you decide/);
  await page.click('[data-same="BK-7"]');
  assert.match(page.text(), /Enter the reason/);
  page.fill("reason-BK-7", "Checked with patient");
  await page.click('[data-same="BK-7"]');
  assert.deepEqual(page.sent, [
    {
      booking_id: "b1",
      key: "key",
      body: { decided_at: AT, verdict: "same", reason: "checked_with_patient" },
    },
  ]);
});

test("before the first roster, the shift is typed", async () => {
  const page = await setup({
    ...view,
    walk_ins: [],
    waiting: [],
    shifts: [],
    services: [],
    payers: [],
  });
  assert.equal(page.at("[data-field-shift]")!.tagName.toLowerCase(), "input");
  assert.match(page.text(), /None is waiting/);
});
