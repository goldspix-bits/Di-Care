import assert from "node:assert/strict";
import test from "node:test";
import type { LabelView } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { WarehouseOperations } from "./warehouse.ts";

const { barcode } = await import("./barcode.ts");
const { mountWarehouse } = await import("./warehouse.ts");
const AT = "2026-12-24T08:00:00.000Z";
const label: LabelView = {
  serial: "DZ-1",
  item_code: "DZ",
  lot_code: "L1",
  expiry: "2099-01-31",
  state: "AVAILABLE",
  source: "Maker",
  external_ref: "DN-1",
  labelled_at: AT,
  labelled_by: "keeper",
  reprints: [],
  reprint_count: 0,
};

async function setup(changes: Partial<WarehouseOperations> = {}) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  mountWarehouse(root, {
    me: "me",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    readStock: async () =>
      ({
        day: null,
        reserved_for_day: null,
        items: [
          {
            item_id: "item",
            code: "DZ",
            base_unit: "each",
            lots: [
              {
                lot_id: "lot",
                lot_code: "L1",
                expiry: null,
                status: "held",
                on_hand: "2",
                reserved: "0",
                usable: "0",
              },
            ],
          },
        ],
      }) as never,
    readReturns: async () => ({ returns: [], more: false }),
    readLabel: async () => label,
    reprint: async (input) => {
      sent.push(["reprint", input]);
      const print = { printed_at: AT, printed_by: "keeper", reason: "torn" };
      return { label: { ...label, reprints: [print], reprint_count: 1 } };
    },
    returnGoods: async (input) => void sent.push(["return", input]),
    print: () => void sent.push(["print", null]),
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

test("a barcode has its start, its check symbol and its stop", () => {
  // Worked out by hand: 104 + 1*33 + 2*34 = 205, and 205 modulo 103 is 102.
  assert.equal(
    barcode("AB").join(""),
    ["211214", "111323", "131123", "411131", "2331112"].join(""),
  );
  assert.throws(() => barcode("é"), /cannot be printed/);
});

test("a label is printed only after its reason is saved", async () => {
  const page = await setup();
  page.fill("label-serial", "dz-1");
  await settle();
  assert.ok(page.at('[data-label-found="DZ-1"]'));
  assert.equal(page.at("[data-print]"), null);
  await page.click("[data-reprint]");
  assert.match(page.text(), /Say why/);
  page.fill("label-reason", "Torn");
  await page.click("[data-reprint]");
  assert.deepEqual(page.sent, [
    [
      "reprint",
      {
        serial: "DZ-1",
        key: "key",
        body: { printed_at: AT, reason: "torn" },
      },
    ],
  ]);
  assert.ok(page.at('[data-print-label="DZ-1"]'));
  await page.click("[data-print]");
  assert.deepEqual(page.sent.at(-1), ["print", null]);
});

test("a unit that is gone gets no new label", async () => {
  const page = await setup({
    readLabel: async () => ({ ...label, state: "RETURNED" }),
  });
  page.fill("label-serial", "DZ-1");
  await settle();
  assert.match(page.text(), /Returned to the supplier/);
  assert.equal(page.at("[data-reprint]"), null);
});

test("goods go back by quantity or by label, never both", async () => {
  const page = await setup();
  page.fill("return-supplier", "Maker");
  page.fill("return-note", "RMA-1");
  page.fill("return-lot", "lot");
  page.fill("return-reason", "Recalled");
  page.fill("return-quantity", "1");
  page.fill("return-labels", "dz-1 dz-2");
  await page.click("[data-save-return]");
  assert.equal(page.sent.length, 0);
  assert.match(page.text(), /either a quantity or each label once/);
  page.fill("return-quantity", "");
  await page.click("[data-save-return]");
  assert.deepEqual(page.sent, [
    [
      "return",
      {
        key: "key",
        body: {
          returned_at: AT,
          supplier: "Maker",
          external_ref: "RMA-1",
          lot_id: "lot",
          quantity: null,
          serials: ["DZ-1", "DZ-2"],
          reason: "recalled",
        },
      },
    ],
  ]);
});
