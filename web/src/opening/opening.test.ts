import assert from "node:assert/strict";
import test from "node:test";
import type { OpeningCount } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { OpeningOperations } from "./opening.ts";

const { mountOpening } = await import("./opening.ts");
const AT = "2026-12-24T08:00:00.000Z";
const count = (changes: Partial<OpeningCount> = {}): OpeningCount => ({
  count_id: "c1",
  state: "open",
  counted_by: "keeper",
  recorded_at: AT,
  signed_by: null,
  signed_at: null,
  reason: null,
  lines: [
    {
      line: 1,
      item_code: "DZ",
      quantity: "2",
      unit: "carton",
      base_quantity: "24",
      base_unit: "each",
      lot_code: "L1",
      expiry: "2099-01-31",
      labels: 0,
    },
  ],
  ...changes,
});
const items = {
  items: [
    {
      item_id: "item",
      code: "DZ",
      base_unit: "each",
      units: [{ conversion_id: "u1", name: "each", factor: "1" }],
    },
  ],
};
const WAREHOUSE = ["stock.receive", "stock.opening.read"];
const LEAD = ["stock.opening.sign", "stock.opening.read"];

async function setup(
  allowed: string[],
  counts: OpeningCount[],
  changes: Partial<OpeningOperations> = {},
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  mountOpening(root, {
    me: "me",
    can: (action) => allowed.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    confirm: async (action, ref) => {
      sent.push(["confirm", [action, ref]]);
      return "proof";
    },
    readItems: async () => items,
    readCounts: async () => ({ counts }),
    record: async (input) => void sent.push(["record", input]),
    sign: async (input) => void sent.push(["sign", input]),
    post: async (input) => void sent.push(["post", input]),
    ...changes,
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
  return { at, click, fill, sent, text: () => page.textContent };
}

test("the warehouse saves a count and cannot sign it", async () => {
  const page = await setup(WAREHOUSE, [count()]);
  assert.equal(page.at("[data-sign]"), null);
  await page.click("[data-save-count]");
  assert.match(page.text(), /at least one line/);
  page.fill("unit", "u1");
  page.fill("quantity", "2");
  page.fill("lot", "L2");
  page.fill("expiry", "2099-01-31");
  page.fill("labels", "a-1 a-2");
  await page.click("[data-add-line]");
  await page.click("[data-save-count]");
  assert.deepEqual(page.sent, [
    [
      "record",
      {
        key: "key",
        body: {
          counted_at: AT,
          lines: [
            {
              item_id: "item",
              conversion_id: "u1",
              quantity: "2",
              lot_code: "L2",
              expiry: "2099-01-31",
              serials: ["A-1", "A-2"],
            },
          ],
        },
      },
    ],
  ]);
  assert.match(page.text(), /not in stock until/);
});

test("the lead signs with a reason and a second factor", async () => {
  const page = await setup(LEAD, [count()]);
  assert.equal(page.at("[data-save-count]"), null);
  assert.match(page.text(), /2 carton DZ \(24 each\), lot L1/);
  await page.click('[data-sign="c1"]');
  assert.deepEqual(page.sent, []);
  page.fill("answer", "Counted together");
  await page.click('[data-sign="c1"]');
  assert.deepEqual(page.sent, [
    ["confirm", ["stock.opening.sign", "opening/c1"]],
    [
      "sign",
      {
        count_id: "c1",
        key: "key",
        body: {
          signed_at: AT,
          verdict: "sign",
          reason: "counted_together",
          proof_id: "proof",
        },
      },
    ],
  ]);
});

test("without the second factor nothing is sent", async () => {
  const page = await setup(LEAD, [count()], {
    confirm: async () => {
      throw new Error("closed");
    },
  });
  page.fill("answer", "Counted together");
  await page.click('[data-return="c1"]');
  assert.deepEqual(page.sent, []);
  assert.match(page.text(), /Nothing was sent/);
});

test("nobody is offered to sign an own count", async () => {
  const page = await setup(LEAD, [count({ counted_by: "me" })]);
  assert.equal(page.at("[data-sign]"), null);
  assert.match(page.text(), /Somebody else has to sign/);
});

test("only a signed count can be put into stock, by the warehouse", async () => {
  const signed = count({ state: "signed", reason: "counted_together" });
  const lead = await setup(LEAD, [signed]);
  assert.equal(lead.at("[data-post]"), null);
  const page = await setup(WAREHOUSE, [
    signed,
    count({ count_id: "c2", state: "returned" }),
  ]);
  assert.equal(page.at('[data-post="c2"]'), null);
  await page.click('[data-post="c1"]');
  assert.deepEqual(page.sent, [
    ["post", { count_id: "c1", key: "key", body: { posted_at: AT } }],
  ]);
});

test("a lot with a history is explained", async () => {
  const page = await setup(WAREHOUSE, [count({ state: "signed" })], {
    post: async () => {
      throw { status: 409, detail: { code: "lot_already_in_stock" } };
    },
  });
  await page.click('[data-post="c1"]');
  assert.match(page.text(), /would count twice/);
});
