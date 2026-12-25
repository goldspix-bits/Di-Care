import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { BriefingOperations } from "./briefing.ts";

const { mountBriefing } = await import("./briefing.ts");
const AT = "2026-12-24T12:00:00.000Z";
const text = {
  briefing_id: "b-1",
  model: "gemini-test",
  outcome: "drafted",
  facts: [
    {
      fact_id: "F1",
      text: "x",
      source: "verified_coverage",
      window: "a week",
      fresh: false,
    },
  ],
  sentences: [
    { text: "2 of 4 were scanned.", facts: ["F1"], hypothesis: false },
    { text: "Some may be missing.", facts: ["F1"], hypothesis: true },
  ],
  decision: null,
};

async function setup(briefing: unknown, canDecide = true) {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  mountBriefing(root, {
    me: "me",
    digest_id: "d-1",
    canDecide,
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => ({ briefing }),
    draft: async (input: unknown) => void sent.push(input),
    decide: async (input: unknown) => void sent.push(input),
  } as unknown as BriefingOperations);
  await settle();
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  return { at, sent, text: () => page.textContent };
}

test("a drafted text names its sources, marks a guess, and waits", async () => {
  const page = await setup(text);
  assert.match(page.text(), /Nobody checked it yet/);
  assert.match(page.text(), /Written by gemini-test\./);
  assert.match(page.text(), /Only a guess: Some may be missing/);
  assert.match(
    page.text(),
    /verified coverage, a week. This source may be out/,
  );
  page.at("[data-text-approve]").click();
  await settle();
  assert.match(page.text(), /Enter the reason/);
  const why = page.at("[data-field-why-text]");
  why.value = "Checked";
  why.dispatchEvent({ type: "input" });
  page.at("[data-text-approve]").click();
  await settle();
  assert.deepEqual(page.sent, [
    {
      key: "key",
      briefing_id: "b-1",
      body: { decided_at: AT, verdict: "approve", reason: "checked" },
    },
  ]);
});

test("without a good text the report stands alone", async () => {
  const refused = await setup({ ...text, outcome: "refused", sentences: [] });
  assert.match(refused.text(), /did not agree with the report/);
  refused.at("[data-text-draft]").click();
  await settle();
  assert.deepEqual(refused.sent, [{ key: "key", body: { requested_at: AT } }]);
  const reader = await setup(null, false);
  assert.match(reader.text(), /There is no text. The report below is complete/);
  assert.equal(reader.at("[data-text-draft]"), null);
});
