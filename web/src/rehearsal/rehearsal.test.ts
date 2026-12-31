import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { RehearsalOperations } from "./rehearsal.ts";

const { mountRehearsal } = await import("./rehearsal.ts");

function setup(problem: string | null = null) {
  const { page, root } = createPage();
  const sent: Record<string, never>[] = [];
  mountRehearsal(root, {
    me: "me",
    share: async (body: never) => {
      sent.push(body);
      return {
        lines: [{ problem }],
        billed_share_minor: 60000,
        collected_share_minor: 54000,
        unresolved_minor: 30000,
      };
    },
    pack: async (body: never) => {
      sent.push(body);
      return {
        used: 2,
        left: 8,
        expired: 0,
        deposit_minor: 600000,
        owed_minor: 0,
        problems: [{ ref: "REFUND-1", problem: "more_than_unused" }],
      };
    },
  } as unknown as RehearsalOperations);
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  const fill = (name: string, value: string) => {
    const node = at(`[data-field-${name}]`);
    node.value = value;
    node.dispatchEvent({ type: "input" });
    node.dispatchEvent({ type: "change" });
  };
  const click = async (name: string) => {
    at(`[data-${name}="true"]`).click();
    await settle();
  };
  return { page, sent, fill, click };
}

test("the share of the example is shown for both contracts", async () => {
  const { page, sent, fill, click } = setup();
  assert.match(page.textContent, /Made-up money/);
  fill("percent", "120");
  await click("share");
  assert.equal(sent.length, 0);
  fill("percent", "20");
  await click("share");
  assert.deepEqual(sent[0]!.rates, [
    { share_bp: 2000, valid_from: "2026-12-01" },
  ]);
  assert.match(page.textContent, /was billed: ₹600\.00/);
  assert.match(page.textContent, /was collected: ₹540\.00/);
  assert.match(page.textContent, /Not explained yet: ₹300\.00/);
});

test("a package shows what is left, and what was not counted", async () => {
  const { page, sent, fill, click } = setup();
  fill("refund", "9000");
  await click("pack");
  assert.equal((sent[0]!.moves as unknown[]).length, 4);
  assert.match(page.textContent, /2 used, 8 left, 0 expired/);
  assert.match(page.textContent, /REFUND-1 was not counted: it is more than/);
});

test("no share is shown when more came in than was billed", async () => {
  const { page, click } = setup("more_than_billed");
  await click("share");
  assert.match(page.textContent, /More came in than was billed/);
  assert.doesNotMatch(page.textContent, /If the contract counts|If it counts/);
});
