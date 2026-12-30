import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { HardwareOperations } from "./hardware.ts";

const { mountHardware } = await import("./hardware.ts");
const AT = "2026-12-24T12:00:00.000Z";
const failed = {
  case_id: "case-1",
  here: true,
  place: "Centre North",
  asset_tag: "SC-1",
  kind: "tablet",
  fault_at: AT,
  diagnosis: "screen_broken",
  reported_at: AT,
  acknowledged_at: null,
  replacement_tag: null,
  courier: null,
  eta: null,
  sent_at: null,
  closed_at: null,
  settled: null,
  late: null,
};
async function setup(actions: string[], board: Record<string, unknown> = {}) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  const note = (name: string) => async (input: unknown) =>
    void sent.push([name, input]);
  mountHardware(root, {
    me: "me",
    can: (action: string) => actions.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => ({ hardware: [], cases: [], silent: [], ...board }),
    register: note("register"),
    report: note("report"),
    acknowledge: note("acknowledge"),
    replace: note("replace"),
    close: note("close"),
    settle: note("settle"),
  } as unknown as HardwareOperations);
  await settle();
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  return {
    at,
    sent,
    text: () => page.textContent ?? "",
    click: async (selector: string) => {
      at(selector)!.click();
      await settle();
    },
    fill: (name: string, value: string) => {
      const node = at(`[data-field-${name}]`)!;
      node.value = value;
      node.dispatchEvent({ type: "input" });
      node.dispatchEvent({ type: "change" });
    },
  };
}

/** What the time field gives for this moment: local digits, without a zone. */
const local = (moment: string): string => {
  const at = new Date(moment);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
};

test("a nurse reports a broken device, and sees who takes care of it", async () => {
  const page = await setup(["hardware.report"], {
    hardware: [{ asset_tag: "SC-1", kind: "scanner", state: "in_use" }],
  });
  await page.click("[data-report]");
  assert.match(page.text(), /Choose the device, and enter when it failed/);
  page.fill("fault-tag", "SC-1");
  page.fill("fault-at", local("2026-12-24T11:30:00Z"));
  page.fill("fault-diagnosis", "Does not read");
  await page.click("[data-report]");
  assert.deepEqual(page.sent, [
    [
      "report",
      {
        key: "key",
        body: {
          recorded_at: AT,
          asset_tag: "SC-1",
          fault_at: "2026-12-24T11:30:00.000Z",
          diagnosis: "does_not_read",
        },
      },
    ],
  ]);
  assert.equal(page.at("[data-register]"), null);
});

test("a depot sends a spare of the same kind to another centre", async () => {
  const page = await setup(["hardware.supply"], {
    hardware: [
      { asset_tag: "TB-9", kind: "tablet", state: "spare" },
      { asset_tag: "PR-9", kind: "printer", state: "spare" },
    ],
    cases: [{ ...failed, here: false, late: "acknowledge" }],
  });
  assert.match(page.text(), /Tablet SC-1 at Centre North: Screen broken/);
  assert.match(page.text(), /not taken up within 30 minutes/);
  assert.doesNotMatch(page.text(), /PR-9.*Courier/);
  page.fill("spare-sc-1", "TB-9");
  page.fill("courier-sc-1", "Rider 7");
  page.fill("eta-sc-1", local("2026-12-24T18:00:00Z"));
  await page.click("[data-replace]");
  assert.deepEqual(page.sent[0], [
    "replace",
    {
      key: "key",
      case_id: "case-1",
      body: {
        recorded_at: AT,
        asset_tag: "TB-9",
        courier: "Rider 7",
        eta: "2026-12-24T18:00:00.000Z",
      },
    },
  ]);
  // Neither the test nor the faulty device is the depot's business there.
  assert.equal(page.at("[data-tested]"), null);
  assert.equal(page.at("[data-returned]"), null);
});

test("a replacement counts only after each test", async () => {
  const page = await setup(["hardware.report"], {
    cases: [
      {
        ...failed,
        acknowledged_at: AT,
        sent_at: AT,
        eta: AT,
        courier: "Rider 7",
        replacement_tag: "TB-9",
      },
    ],
  });
  await page.click("[data-test-scanned]");
  await page.click("[data-tested]");
  assert.match(page.text(), /Do each test with the replacement first/);
  await page.click("[data-test-synced]");
  await page.click("[data-tested]");
  assert.deepEqual(page.sent, [
    [
      "close",
      {
        key: "key",
        case_id: "case-1",
        body: { recorded_at: AT, scanned: true, synced: true },
      },
    ],
  ]);
});

test("a silent tablet is named, and a manager settles the faulty device", async () => {
  const page = await setup(["hardware.register"], {
    cases: [failed],
    silent: [{ device_id: "abcdef12-0000", last_contact: AT }],
  });
  assert.match(page.text(), /Tablet ABCDEF12 had no contact since/);
  await page.click("[data-quarantined]");
  assert.deepEqual(page.sent[0]?.[0], "settle");
});
