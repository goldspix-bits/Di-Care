import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ReceivingOperations } from "./receiving.ts";

const { mountReceiving } = await import("./receiving.ts");
const AT = "2026-12-24T08:00:00.000Z";
const items = {
  items: [
    {
      item_id: "item",
      code: "DIALYZER",
      base_unit: "each",
      units: [
        { conversion_id: "u1", name: "each", factor: "1" },
        { conversion_id: "u12", name: "carton", factor: "12" },
      ],
    },
  ],
};
const receipts = {
  more: true,
  receipts: [
    {
      receipt_id: "r",
      source: "Supplier A",
      external_ref: "DN-1",
      recorded_at: AT,
      recorded_by: "keeper",
      lines: [
        {
          line: 1,
          item_code: "DIALYZER",
          quantity: "2",
          unit: "carton",
          base_quantity: "24",
          base_unit: "each",
          lot_code: "L1",
          expiry: null,
          labels: 0,
        },
      ],
    },
  ],
};

async function setup(changes: Partial<ReceivingOperations> = {}) {
  const page = createPage();
  const received: Parameters<ReceivingOperations["receive"]>[0][] = [];
  const added: Parameters<ReceivingOperations["addItem"]>[0][] = [];
  let keys = 0;
  mountReceiving(page.root as unknown as HTMLElement, {
    me: "keeper",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => `key-${++keys}`,
    readItems: async () => items,
    readReceipts: async () => receipts,
    addItem: async (input) => void added.push(input),
    receive: async (input) => void received.push(input),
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
  const fill = (name: string, value: string, event = "input") => {
    const node = at(`[data-field-${name}]`)!;
    node.value = value;
    node.dispatchEvent(new Event(event));
  };
  const line = (labels = "d1 D2") => {
    fill("unit", "u1", "change");
    fill("quantity", "2");
    fill("lot", " L2 ");
    fill("expiry", "2027-06-30");
    fill("labels", labels);
  };
  return {
    at,
    click,
    fill,
    line,
    received,
    added,
    text: () => page.root.textContent ?? "",
  };
}

test("a delivery is saved as one request with every line", async () => {
  const page = await setup();
  page.fill("source", "Supplier A");
  page.fill("reference", "DN-2");
  page.line();
  await page.click("[data-add-line]");
  await page.click("[data-save-delivery]");
  assert.deepEqual(page.received, [
    {
      key: "key-1",
      body: {
        received_at: AT,
        source: "Supplier A",
        external_ref: "DN-2",
        lines: [
          {
            item_id: "item",
            conversion_id: "u1",
            quantity: "2",
            lot_code: "L2",
            expiry: "2027-06-30",
            serials: ["D1", "D2"],
          },
        ],
      },
    },
  ]);
  assert.match(page.text(), /Delivery DN-2 is saved/);
  assert.equal(page.at('[data-line="1"]'), null);
});

test("nothing is sent while something is missing", async () => {
  const page = await setup();
  await page.click("[data-save-delivery]");
  assert.match(page.text(), /at least one line/);
  await page.click("[data-add-line]");
  assert.match(page.text(), /Choose the item/);
  page.line();
  page.fill("quantity", "0.0");
  await page.click("[data-add-line]");
  assert.match(page.text(), /above zero/);
  page.line();
  page.fill("expiry", "");
  await page.click("[data-add-line]");
  assert.match(page.text(), /package shows none/);
  page.line("D1 d1");
  await page.click("[data-add-line]");
  assert.match(page.text(), /scanned twice/);
  assert.equal(page.at('[data-line="1"]'), null);
  assert.equal(page.received.length, 0);
});

test("a package without an expiry date has to be named as such", async () => {
  const page = await setup();
  page.line("");
  await page.click("[data-no-expiry]");
  assert.equal(page.at("[data-field-expiry]"), null);
  await page.click("[data-add-line]");
  assert.match(page.at('[data-line="1"]')!.textContent ?? "", /no expiry/);
  await page.click('[data-remove="1"]');
  assert.equal(page.at('[data-line="1"]'), null);
});

test("a lost answer repeats the identical request", async () => {
  const seen: unknown[] = [];
  const page = await setup({
    receive: async (input) => {
      seen.push(input);
      if (seen.length === 1) throw new Error("lost");
    },
  });
  page.fill("source", "Supplier A");
  page.fill("reference", "DN-3");
  page.line();
  await page.click("[data-add-line]");
  await page.click("[data-save-delivery]");
  assert.ok(page.at('[data-unanswered="delivery"]'));
  await page.click('[data-retry="delivery"]');
  assert.equal(seen.length, 2);
  assert.deepEqual(seen[0], seen[1]);
  assert.match(page.text(), /is saved/);
});

test("a refusal says why and keeps the lines", async () => {
  const page = await setup({
    receive: async () => {
      throw { status: 409, detail: { code: "label_in_use" } };
    },
  });
  page.fill("source", "Supplier A");
  page.fill("reference", "DN-4");
  page.line();
  await page.click("[data-add-line]");
  await page.click("[data-save-delivery]");
  assert.match(page.text(), /already on another unit/);
  assert.ok(page.at('[data-line="1"]'));
});

test("an item is saved with its pack, and earlier deliveries are listed", async () => {
  const page = await setup();
  page.fill("item-code", "GLOVES");
  page.fill("item-base", "pair");
  page.fill("item-pack", "box");
  await page.click("[data-save-item]");
  assert.match(page.text(), /A pack needs its name and its content/);
  page.fill("item-factor", "50");
  await page.click("[data-save-item]");
  assert.deepEqual(page.added[0]!.body, {
    added_at: AT,
    code: "GLOVES",
    base_unit: "pair",
    packs: [{ name: "box", factor: "50" }],
  });
  const listed = page.at('[data-receipt="DN-1"]')!.textContent ?? "";
  assert.match(
    listed,
    /2 carton DIALYZER \(24 each\), lot L1, no expiry shown/,
  );
  assert.match(page.text(), /older deliveries/);
});

test("a line that was typed and not added is never lost with the delivery", async () => {
  let saved = 0;
  const page = await setup({ receive: async () => void saved++ });
  page.fill("source", "Supplier A");
  page.fill("reference", "DN-9");
  page.line("DZ-1 DZ-2");
  await page.click("[data-add-line]");
  page.fill("lot", "L7");
  await page.click("[data-save-delivery]");
  assert.equal(saved, 0);
  assert.match(page.text(), /last line was not added/);
  assert.equal(page.at("[data-field-lot]")!.value, "L7");
  page.fill("lot", "");
  await page.click("[data-save-delivery]");
  assert.equal(saved, 1);
});
