import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { PaperOperations } from "./paper.ts";

const { mountPaper } = await import("./paper.ts");
const AT = "2026-12-24T12:00:00.000Z";
const entry = {
  session_id: "s1",
  source_booking_id: "B-1",
  service_date: "2026-12-24",
  shift_code: "AM",
  paper_ref: "S-1",
  station_id: "station-1",
  started_at: "2026-12-24T06:00:00Z",
  ended_at: "2026-12-24T10:00:00Z",
  state: "completed",
  entered_at: "2026-12-24T11:00:00Z",
  entered_by: "nurse",
  verdict: null,
  reason: null,
};
async function setup(entries: unknown[], canReview = true) {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  mountPaper(root, {
    me: "boss",
    canReview,
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key-1",
    read: async () => ({ entries }),
    review: async (input: unknown) => void sent.push(input),
  } as unknown as PaperOperations);
  await settle();
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  return { at, sent, text: () => page.textContent ?? "" };
}

test("a sheet is compared with a reason", async () => {
  const page = await setup([entry]);
  page.at("[data-sheet-confirm]")!.click();
  await settle();
  assert.match(page.text(), /Write what you compared/);
  const field = page.at("[data-field-sheet-s-1]")!;
  field.value = "Same times and water log";
  field.dispatchEvent({ type: "input" });
  page.at("[data-sheet-confirm]")!.click();
  await settle();
  assert.deepEqual(page.sent, [
    {
      session_id: "s1",
      key: "key-1",
      body: {
        reviewed_at: AT,
        verdict: "confirmed",
        reason: "same_times_and_water_log",
      },
    },
  ]);
  assert.match(page.text(), /Sheet S-1 is confirmed/);
});

test("whoever entered a sheet, or may not compare, gets no buttons", async () => {
  for (const page of [
    await setup([{ ...entry, entered_by: "boss" }]),
    await setup([entry], false),
  ]) {
    assert.equal(page.at("[data-sheet-confirm]"), null);
    assert.match(page.text(), /Waits for a manager who did not enter it/);
  }
  const done = await setup([
    { ...entry, verdict: "disputed", reason: "other_station" },
  ]);
  assert.match(done.text(), /Disputed: Other station/);
});
