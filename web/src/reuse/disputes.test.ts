import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ReuseOperations } from "./reuse.ts";

const { mountReuse } = await import("./reuse.ts");
const AT = "2026-12-24T08:00:00.000Z";

async function setup(
  actions: string[],
  readDisputes: ReuseOperations["readDisputes"],
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  mountReuse(root, {
    me: "me",
    can: (action: string) => actions.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key-1",
    readPolicies: async () => ({ policies: [], items: [] }),
    readDisputes,
    discard: async (input: unknown) => {
      sent.push(["discard", input]);
      return {
        receipt: { event_id: "event-1", accepted_at: AT },
        serial: { serial: "DZ-1", state: "DISCARDED" },
      };
    },
  } as unknown as ReuseOperations);
  await settle();
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  return { at, click, sent, text: () => page.textContent ?? "" };
}

test("reports that compete are shown, and the unit can be discarded", async () => {
  const claim = {
    claim_id: "c1",
    session_id: "s1",
    patient_id: "patient-1",
    decision: "accepted",
    reason: null,
    occurred_at: AT,
    received_at: AT,
    recorded_by: "me",
  };
  const dispute = {
    dispute_id: "d1",
    serial_id: "unit-1",
    serial: "DZ-1",
    expected_version: 2,
    opened_at: AT,
    discarded: false,
    claims: [
      { ...claim, serial: "DZ-9" },
      {
        ...claim,
        decision: "contested",
        reason: "serial_changed",
        serial: "DZ-1",
      },
    ],
  };
  const gone = { ...dispute, serial: "DZ-2", discarded: true, claims: [] };
  const page = await setup(
    ["stock.read", "stock.discard"],
    async () => ({ disputes: [dispute, gone] }) as never,
  );
  assert.match(page.text(), /DZ-1 is on hold/);
  // The accepted report was about another dialyzer, and says so.
  assert.match(page.text(), /Reported for DZ-9\. Used/);
  assert.doesNotMatch(page.text(), /Reported for DZ-1/);
  assert.match(page.text(), /somebody else used the dialyzer meanwhile/);
  assert.equal(page.at('[data-pick="DZ-2"]'), null);
  await page.click('[data-pick="DZ-1"]');
  page.at("[data-discard]")!.click();
  // Another one would stand in the form while this one is under way.
  assert.equal(page.at('[data-pick="DZ-1"]')!.disabled, true);
  await settle();
  assert.deepEqual(page.sent, [
    [
      "discard",
      {
        serial: "DZ-1",
        key: "key-1",
        body: { discarded_at: AT, reason: "reports_do_not_fit_together" },
      },
    ],
  ]);
});

test("disputes stay hidden from people who may not read stock", async () => {
  const page = await setup(["reuse.test"], async () =>
    assert.fail("not asked"),
  );
  assert.doesNotMatch(page.text(), /do not fit together/);
});
