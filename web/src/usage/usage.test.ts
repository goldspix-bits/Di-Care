import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { UsageOperations } from "./usage.ts";

const { mountUsage } = await import("./usage.ts");
const report = {
  schema_version: 1,
  deployment_id: "0f0f0f0f-0000-4000-8000-000000000001",
  deployment_type: "self_hosted",
  release: "0.1.0",
  event: "install",
  week_start: null,
  scan_used: null,
};
const choice = (n: number, reporting: boolean) => ({
  choice: n,
  reporting,
  source: "screen",
  own: true,
  made_at: "2026-12-24T10:00:00Z",
});

test("the notice comes first, and the switch goes off at any time", async () => {
  const { page, root } = createPage();
  const sent: { reporting: boolean; seen: number }[] = [];
  const choices: ReturnType<typeof choice>[] = [];
  mountUsage(root, {
    me: "me",
    now: () => 0,
    read: async () => ({
      destination: null,
      choice: choices[0] ?? null,
      off_by_configuration: false,
      preview: [
        report,
        { ...report, event: "week", week_start: "2026-12-14", scan_used: true },
      ],
      choices: [...choices],
      reports: [],
    }),
    choose: async ({
      body,
    }: {
      body: { reporting: boolean; seen: number };
    }) => {
      sent.push({ reporting: body.reporting, seen: body.seen });
      choices.unshift(choice(choices.length + 1, body.reporting));
    },
  } as unknown as UsageOperations);
  await settle();
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  assert.equal(sent.length, 0);
  assert.ok(at('[data-usage-state="none"]'));
  assert.match(page.textContent, /Never sent: patients/);
  assert.match(page.textContent, /week of 2026-12-14, scanning used: yes/);
  assert.match(page.textContent, /has no address, so nothing is sent/);
  at("[data-usage-on]").click();
  await settle();
  assert.ok(at('[data-usage-state="on"]'));
  at("[data-usage-off]").click();
  await settle();
  assert.ok(at('[data-usage-state="off"]'));
  assert.deepEqual(sent, [
    { reporting: true, seen: 0 },
    { reporting: false, seen: 1 },
  ]);
});

test("the configuration can hold the switch off", async () => {
  const { page, root } = createPage();
  mountUsage(root, {
    me: "me",
    read: async () => ({
      destination: "https://reports.example.invalid/v1",
      choice: null,
      off_by_configuration: true,
      preview: [report],
      choices: [],
      reports: [],
    }),
    choose: async () => assert.fail("nothing to choose"),
  } as unknown as UsageOperations);
  await settle();
  assert.match(page.textContent, /The configuration says so/);
  assert.equal(page.querySelector("[data-usage-on]"), null);
  assert.equal(page.querySelector("[data-usage-off]"), null);
});
