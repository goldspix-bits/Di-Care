import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { TabletsOperations } from "./tablets.ts";

const { mountTablets } = await import("./tablets.ts");
const AT = "2026-12-24T08:00:00Z";
const device = (id: string, revoked_at: string | null = null) => ({
  device_id: `${id}-0000-0000-0000-000000000000`,
  enrolled_at: AT,
  enrolled_by: "manager",
  revoked_at,
  last_received_at: null as string | null,
  quarantined: 0,
});

async function setup(changes: Partial<TabletsOperations> = {}) {
  const page = createPage();
  const sent: Parameters<TabletsOperations["revokeDevice"]>[0][] = [];
  const dispose = mountTablets(page.root as unknown as HTMLElement, {
    me: "manager",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key-1",
    listDevices: async () => ({
      devices: [
        { ...device("aaaa1111"), quarantined: 2, last_received_at: AT },
        device("bbbb2222", AT),
      ],
      more: true,
    }),
    readQuarantine: async () => ({
      events: [
        {
          device_id: device("aaaa1111").device_id,
          sequence: 1,
          event_id: "e",
          kind: "reading",
          recorded_by: "nurse",
          occurred_at: AT,
          received_at: AT,
          reason: "clock_ahead",
        },
      ],
      total: 2,
      waiting: 0,
      oldest_received_at: AT,
    }),
    revokeDevice: async (input) => {
      sent.push(input);
    },
    ...changes,
  });
  await settle();
  const at = (selector: string) =>
    (page.root as unknown as FakeElement).querySelector(
      selector,
    ) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  return { at, click, dispose, sent, text: () => page.root.textContent ?? "" };
}

test("a manager sees every tablet and what did not count", async () => {
  const { at, text } = await setup();
  assert.ok(at('[data-device="AAAA1111/on"]'));
  assert.ok(at('[data-device="BBBB2222/stopped"]'));
  assert.equal(at('[data-choose="BBBB2222"]'), null);
  assert.ok(at('[data-kept="reading/clock_ahead"]'));
  for (const words of [
    "2 did not count.",
    "the clock of the tablet was ahead",
    "older tablets",
    "2 in all",
  ])
    assert.ok(text().includes(words), words);
});

test("stopping needs a second step and a reason", async () => {
  const { at, click, sent, text } = await setup();
  await click('[data-choose="AAAA1111"]');
  await click('[data-stop="AAAA1111"]');
  assert.equal(sent.length, 0);
  assert.ok(at('[data-refused="devices"]'));
  await click('[data-keep="AAAA1111"]');
  assert.equal(at('[data-stop="AAAA1111"]'), null);
  await click('[data-choose="AAAA1111"]');
  const field = at('[data-field-stop-reason="true"]')!;
  field.value = "Lost in taxi";
  field.dispatchEvent({ type: "input" } as never);
  await click('[data-stop="AAAA1111"]');
  assert.deepEqual(sent, [
    {
      device_id: device("aaaa1111").device_id,
      key: "key-1",
      body: { occurred_at: "2026-12-24T08:00:00.000Z", reason: "lost_in_taxi" },
    },
  ]);
  assert.ok(text().includes("Tablet AAAA1111 is stopped."));
});

test("a list without an answer says so", async () => {
  const { at, text } = await setup({
    listDevices: () => Promise.reject(new TypeError("network")),
  });
  assert.ok(at('[data-trouble="true"]'));
  assert.ok(text().includes("may be out of date"));
});

test("nothing is drawn after the view was closed", async () => {
  let answer: (value: never) => void = () => undefined;
  const { dispose, text } = await setup({
    listDevices: () => new Promise((resolve) => (answer = resolve)),
  });
  dispose();
  answer({ devices: [device("aaaa1111")], more: false } as never);
  await settle();
  assert.equal(text(), "");
});
