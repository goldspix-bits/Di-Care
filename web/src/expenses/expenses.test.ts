import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ExpenseOperations } from "./expenses.ts";

const { mountExpenses } = await import("./expenses.ts");
const AT = "2026-12-24T12:00:00.000Z";
const bill = {
  expense_id: "e-1",
  revision: 1,
  source_ref: "REC-1",
  category: "maintenance",
  amount_minor: 90000,
  currency: "INR",
  reason: null,
  evidence_ref: "REC-1",
  reverses_id: null,
  state: "open",
  requested_by: "clerk",
  requested_at: AT,
  decision: null,
  export: null,
};
const facts = {
  expense_id: "e-1",
  supplier: "Service Co",
  billed_on: "2026-12-20",
  asset_ref: "RO-2",
  evidence_id: "f-1",
  evidence_type: "image/jpeg",
  similar: ["e-2"],
};
async function setup(
  actions: string[],
  found: Record<string, unknown> = {},
  more: Record<string, unknown> = {},
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  const note = (name: string) => async (input: unknown) =>
    void sent.push([name, input]);
  const close = mountExpenses(root, {
    me: "me",
    can: (action: string) => actions.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    confirm: async (action: string, ref: string) => {
      sent.push(["confirm", `${action} ${ref}`]);
      return "proof";
    },
    read: async () => ({ expenses: [], details: [], ...found }),
    shrink: async (file: unknown) => file,
    keep: async (input: unknown) => {
      sent.push(["keep", input]);
      return {
        evidence: {
          evidence_id: "f-9",
          media_type: "image/jpeg",
          seen_before: "f-1",
        },
      };
    },
    show: async (id: string) => `blob:${id}`,
    hide: (url: string) => sent.push(["hide", url]),
    propose: async () => ({
      photo: {
        photo_id: "p-1",
        outcome: "proposed",
        fields: [
          { name: "source_ref", value: "REC-7" },
          { name: "supplier", value: null },
          { name: "billed_on", value: "2026-12-20" },
          { name: "amount", value: "1250.00" },
          { name: "currency", value: "INR" },
        ],
      },
    }),
    confirmed: note("confirmed"),
    request: note("request"),
    undo: note("undo"),
    decide: note("decide"),
    ...more,
  } as unknown as ExpenseOperations);
  await settle();
  const at = (selector: string) =>
    page.querySelector(selector) as FakeElement | null;
  return {
    at,
    close,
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

test("a bill is entered with its photo, beside the photo", async () => {
  const page = await setup(["finance.expense.request"]);
  const file = page.at("[data-field-photo]")! as unknown as {
    files: unknown[];
    dispatchEvent: (event: unknown) => void;
  };
  file.files = ["photo"];
  file.dispatchEvent({ type: "change" });
  await settle();
  assert.deepEqual(page.sent[0], [
    "keep",
    { key: "key", occurred_at: AT, body: "photo" },
  ]);
  assert.ok(page.at('[data-bill="f-9"]'));
  assert.match(page.text(), /This file was sent before/);
  await page.click("[data-enter]");
  assert.match(page.text(), /Enter the bill number, the supplier/);
  page.fill("source", "REC-9");
  page.fill("supplier", "Service Co");
  page.fill("billed_on", "2026-12-20");
  page.fill("amount", "900.50");
  await page.click("[data-enter]");
  const request = page.sent.find(([name]) => name === "request")![1];
  assert.deepEqual(request, {
    key: "key",
    body: {
      requested_at: AT,
      source_ref: "REC-9",
      category: "maintenance",
      amount_minor: 90050,
      currency: "INR",
      evidence_ref: "REC-9",
      facts: {
        supplier: "Service Co",
        billed_on: "2026-12-20",
        asset_ref: null,
        evidence_id: "f-9",
      },
    },
  });
  assert.deepEqual(page.sent.at(-1), ["hide", "blob:f-9"]);
});

test("the approver sees a similar bill, and decides with a second factor", async () => {
  const page = await setup(["finance.expense.decide"], {
    expenses: [
      bill,
      { ...bill, expense_id: "e-2", source_ref: "REC-2", state: "approved" },
    ],
    details: [facts],
  });
  assert.equal(page.at("[data-enter]"), null);
  assert.match(page.text(), /Service Co, 2026-12-20, for RO-2/);
  assert.match(page.text(), /This looks like REC-2/);
  await page.click("[data-show]");
  assert.ok(page.at('[data-bill="f-1"]'));
  await page.click("[data-return]");
  assert.match(page.text(), /Enter the reason/);
  page.fill("why", "Wrong category");
  await page.click("[data-return]");
  assert.deepEqual(page.sent.slice(0, 2), [
    ["confirm", "finance.expense.decide expense/e-1"],
    [
      "decide",
      {
        expense_id: "e-1",
        key: "key",
        body: {
          decided_at: AT,
          verdict: "return",
          reason: "wrong_category",
          proof_id: "proof",
        },
      },
    ],
  ]);
});

test("nobody decides on their own bill, and only an accepted one is undone", async () => {
  const own = await setup(["finance.expense.decide"], {
    expenses: [{ ...bill, requested_by: "me" }],
  });
  assert.equal(own.at("[data-approve]"), null);
  assert.match(own.text(), /Somebody else has to decide/);
  const done = await setup(["finance.expense.request"], {
    expenses: [
      {
        ...bill,
        state: "approved",
        export: { line_id: "l", status: "accepted", receiver_ref: "r" },
      },
    ],
  });
  await done.click("[data-wrong]");
  done.fill("why", "Paid twice");
  await done.click("[data-undo]");
  assert.deepEqual(done.sent, [
    [
      "undo",
      {
        key: "key",
        expense_id: "e-1",
        body: { requested_at: AT, reason: "paid_twice", evidence_ref: "REC-1" },
      },
    ],
  ]);
});

test("proposed values fill the form, and a person completes and sends them", async () => {
  const page = await setup(["finance.expense.request"]);
  const file = page.at("[data-field-photo]")! as unknown as {
    files: unknown[];
    dispatchEvent: (event: unknown) => void;
  };
  file.files = ["photo"];
  file.dispatchEvent({ type: "change" });
  await settle();
  await page.click("[data-propose]");
  assert.match(page.text(), /Proposed only. Compare each value/);
  await page.click("[data-enter]");
  // The bill does not say who it is from, so the person has to.
  assert.match(page.text(), /Enter the bill number, the supplier/);
  page.fill("supplier", "Service Co");
  await page.click("[data-enter]");
  const names = page.sent.map(([name]) => name);
  assert.ok(names.indexOf("request") < names.indexOf("confirmed"));
  const { body } = page.sent.find(([name]) => name === "confirmed")![1] as {
    body: { fields: unknown };
  };
  assert.deepEqual(body.fields, {
    source_ref: "REC-7",
    supplier: "Service Co",
    billed_on: "2026-12-20",
    amount: "1250.00",
    currency: "INR",
    asset: null,
  });
});

test("values that were read from another photo are not taken over", async () => {
  let answer: () => void = () => {};
  let kept = 0;
  const page = await setup(
    ["finance.expense.request"],
    {},
    {
      keep: async () => ({
        evidence: {
          evidence_id: `f-${++kept}`,
          media_type: "image/jpeg",
          seen_before: null,
        },
      }),
      propose: () =>
        new Promise((resolve) => {
          answer = () =>
            resolve({
              photo: {
                photo_id: "p-1",
                outcome: "proposed",
                fields: [{ name: "amount", value: "1250.00" }],
              },
            });
        }),
    },
  );
  const take = async () => {
    const file = page.at("[data-field-photo]")! as unknown as {
      files: unknown[];
      dispatchEvent: (event: unknown) => void;
    };
    file.files = ["photo"];
    file.dispatchEvent({ type: "change" });
    await settle();
  };
  await take();
  page.at("[data-propose]")!.click();
  await settle();
  await take();
  answer();
  await settle();
  assert.equal(page.at("[data-field-amount]")!.value, "");
  assert.match(page.text(), /another photo/);
});

test("a photo that cannot be read is not called saved", async () => {
  const page = await setup(["finance.expense.request"], undefined, {
    shrink: async () => {
      throw new Error("no picture");
    },
  });
  const file = page.at("[data-field-photo]")! as unknown as {
    files: unknown[];
    dispatchEvent: (event: unknown) => void;
  };
  file.files = ["file"];
  file.dispatchEvent({ type: "change" });
  await settle();
  assert.match(page.text(), /This photo cannot be read. Take it again/);
  assert.equal(page.at("[data-saved]"), null);
  assert.deepEqual(page.sent, []);
});
