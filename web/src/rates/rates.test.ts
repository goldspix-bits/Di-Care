import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { RateOperations } from "./rates.ts";

const { mountRates } = await import("./rates.ts");
const { minor, money } = await import("./money.ts");
const AT = "2026-12-24T12:00:00.000Z";
const line = {
  setting: "centre",
  payer: "PAYER",
  contract: "C26",
  package: "HD",
  service: "HD-FIRST",
  disposition: "FIRST",
};
const rate = {
  ...line,
  rate_id: "rate-1",
  package_version: 1,
  amount_minor: 300000,
  currency: "INR",
  effective_from: "2026-04-01",
  effective_until: null,
  source_ref: null,
  inclusions: [],
  extras: [],
};
const change = {
  ...line,
  change_id: "change-1",
  kind: "replace",
  replaces_id: "rate-1",
  present_amount_minor: 300000,
  amount_minor: 310050,
  currency: "INR",
  effective_from: "2027-01-01",
  effective_until: null,
  source_ref: "letter/7",
  inclusions: ["KIT"],
  extras: [],
  state: "open",
  requested_by: "clerk",
  requested_at: AT,
  decision: null,
};
async function setup(
  actions: string[],
  board: Record<string, unknown> = {},
  more: Partial<RateOperations> = {},
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  const note = (name: string) => async (input: unknown) =>
    void sent.push([name, input]);
  mountRates(root, {
    me: "me",
    can: (action: string) => actions.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    confirm: async (action: string, ref: string) => {
      sent.push(["confirm", `${action} ${ref}`]);
      return "proof";
    },
    read: async () => ({
      today: "2026-12-24",
      rates: [rate],
      changes: [],
      unpriced: [],
      ...board,
    }),
    add: note("add"),
    price: note("price"),
    end: note("end"),
    decide: note("decide"),
    ...more,
  } as unknown as RateOperations);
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

test("money is read and shown to the last paisa", () => {
  assert.deepEqual(
    ["3000", "3,000.5", "₹0.05", "3000.005", "", "-1", "1e3"].map(minor),
    [300000, 300050, 5, null, null, null, null],
  );
  assert.equal(money(300050), "₹3,000.50");
  assert.equal(money(5), "₹0.05");
  assert.equal(money(-100, "USD"), "−USD 1.00");
  assert.equal(money(3000, "JPY"), "JPY 3000 in its smallest unit");
});

test("finance asks for another price, and cannot decide", async () => {
  const page = await setup(["finance.rate.request"], { changes: [change] });
  assert.match(page.text(), /₹3,100\.50 from 2027-01-01 on, instead of/);
  assert.match(page.text(), /Somebody else has to approve this/);
  assert.equal(page.at("[data-approve]"), null);
  page.fill("target", "rate-1");
  page.fill("from", "2027-02-01");
  page.fill("source", "letter/8");
  await page.click("[data-ask]");
  assert.match(page.text(), /Enter the price/);
  page.fill("amount", "3200");
  await page.click("[data-ask]");
  assert.deepEqual(page.sent, [
    [
      "price",
      {
        key: "key",
        rate_id: "rate-1",
        body: {
          requested_at: AT,
          source_ref: "letter/8",
          effective_from: "2027-02-01",
          amount_minor: 320000,
          effective_until: null,
          inclusions: [],
          extras: [],
        },
      },
    ],
  ]);
});

test("a rate ends without a price, and a new one needs every code", async () => {
  const page = await setup(["finance.rate.request"], { unpriced: [line] });
  assert.match(page.text(), /No rate today: PAYER, HD-FIRST/);
  page.fill("target", "rate-1");
  page.fill("kind", "end");
  assert.equal(page.at("[data-field-amount]"), null);
  page.fill("from", "2027-02-01");
  page.fill("source", "letter/9");
  await page.click("[data-ask]");
  assert.equal(page.sent[0]?.[0], "end");
  page.fill("target", "new");
  page.fill("from", "2027-02-01");
  page.fill("source", "letter/9");
  page.fill("amount", "10");
  await page.click("[data-ask]");
  assert.match(page.text(), /Enter each code/);
});

test("the approver confirms with a second factor, and nothing goes without it", async () => {
  const page = await setup(["finance.rate.decide"], { changes: [change] });
  assert.equal(page.at("[data-ask]"), null);
  await page.click("[data-approve]");
  assert.match(page.text(), /Enter the reason/);
  page.fill("why", "Checked the letter");
  await page.click("[data-approve]");
  assert.deepEqual(page.sent, [
    ["confirm", "finance.rate.decide rate/change-1"],
    [
      "decide",
      {
        change_id: "change-1",
        key: "key",
        body: {
          decided_at: AT,
          verdict: "approve",
          reason: "checked_the_letter",
          proof_id: "proof",
        },
      },
    ],
  ]);
  const refused = await setup(
    ["finance.rate.decide"],
    { changes: [change] },
    { confirm: () => Promise.reject(new Error("closed")) },
  );
  refused.fill("why", "Checked");
  await refused.click("[data-approve]");
  assert.match(refused.text(), /Nothing was sent/);
  assert.deepEqual(refused.sent, []);
});

test("the end of a rate names its own currency", async () => {
  const end = {
    ...change,
    kind: "end",
    amount_minor: null,
    currency: null,
    inclusions: [],
  };
  const dollars = { ...rate, currency: "USD" };
  const known = await setup([], { rates: [dollars], changes: [end] });
  assert.match(known.text(), /on\. Now USD 3,000\.00\./);
  const unknown = await setup([], { rates: [], changes: [end] });
  assert.doesNotMatch(unknown.text(), /₹|Now/);
});

test("another price keeps what the rate includes and its extras", async () => {
  const extras = [{ code: "EPO", amount_minor: 50000 }];
  const page = await setup(["finance.rate.request"], {
    rates: [{ ...rate, inclusions: ["KIT", "LAB"], extras }],
    changes: [{ ...change, extras }],
  });
  assert.match(page.text(), /Extra: EPO ₹500\.00/);
  page.fill("target", "rate-1");
  assert.equal(page.at("[data-field-inclusions]")!.value, "KIT, LAB");
  page.fill("amount", "3200");
  page.fill("from", "2027-02-01");
  page.fill("source", "letter/8");
  await page.click("[data-ask]");
  const [, sent] = page.sent[0] as [string, { body: Record<string, unknown> }];
  assert.deepEqual(sent.body.inclusions, ["KIT", "LAB"]);
  assert.deepEqual(sent.body.extras, extras);
});

test("a price in a currency without hundredths is refused, not multiplied", async () => {
  const page = await setup(["finance.rate.request"], {
    rates: [{ ...rate, currency: "JPY" }],
  });
  page.fill("target", "rate-1");
  page.fill("amount", "3000");
  page.fill("from", "2027-02-01");
  page.fill("source", "letter/8");
  await page.click("[data-ask]");
  assert.equal(page.sent.length, 0);
  assert.match(page.text(), /price in JPY cannot be entered here/);
});
