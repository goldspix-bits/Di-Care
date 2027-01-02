import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { InvoiceOperations } from "./invoices.ts";

const { COLUMNS, readLines } = await import("./lines.ts");
const { mountInvoices } = await import("./invoices.ts");
const GOOD = "HIMS,INV-1/1,1,B-1,2026-12-20,HD-FIRST,3000.50,inr,first";

test("a file is read whole, and an empty amount is no zero", () => {
  assert.deepEqual(
    readLines(
      `\uFEFF${COLUMNS}\r\n${GOOD}\r\n\r\nHIMS,INV-1/2,2,B-2,2026-12-20,HD,,,\n`,
    ),
    [
      {
        source: "HIMS",
        line_ref: "INV-1/1",
        revision: 1,
        source_booking_id: "B-1",
        service_date: "2026-12-20",
        code: "HD-FIRST",
        amount_minor: 300050,
        currency: "INR",
        ownership: "FIRST",
      },
      {
        source: "HIMS",
        line_ref: "INV-1/2",
        revision: 2,
        source_booking_id: "B-2",
        service_date: "2026-12-20",
        code: "HD",
        amount_minor: null,
        currency: null,
        ownership: null,
      },
    ],
  );
});

test("one wrong line stops the file and is named", () => {
  for (const [row, expected] of [
    ["", /no invoice line/],
    [GOOD.replace("3000.50", "3.000,5"), /Line 2: 9 columns/],
    [GOOD.replace("3000.50", "lots"), /Line 2: write the amount/],
    [GOOD.replace("2026-12-20", "20/12/2026"), /write the date/],
    [GOOD.replace(",1,", ",0,"), /revision/],
    [GOOD.replace("first", "mine"), /ownership/],
    [GOOD.replace("3000.50,inr", "3000,jpy"), /amount in JPY/],
    [GOOD.replace("B-1", '"B-1"'), /quotation/],
    [GOOD.replace("B-1", ""), /are needed/],
  ] as const)
    assert.match(String(readLines(`${COLUMNS}\n${row}`)), expected, row);
  assert.match(String(readLines(GOOD)), /The first line has to be/);
});

test("one typed line is compared, and the answer is shown", async () => {
  const { page, root } = createPage();
  const sent: { body: { lines: { amount_minor: number }[] } }[] = [];
  mountInvoices(root, {
    me: "me",
    createIdempotencyKey: () => "key",
    send: async (input: never) => {
      sent.push(input);
      return {
        added: 1,
        unchanged: 0,
        reviews: [{ source_booking_id: "B-1", state: "mismatch" }],
      };
    },
  } as unknown as InvoiceOperations);
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  const click = async () => {
    at("[data-send-line]").click();
    await settle();
  };
  await click();
  assert.match(page.textContent, /are needed/);
  for (const [name, value] of [
    ["source_booking_id", "B-1"],
    ["service_date", "2026-12-20"],
    ["line_ref", "INV-1/1"],
    ["code", "HD-FIRST"],
    ["amount", "3000"],
  ] as const) {
    const node = at(`[data-field-${name}]`);
    node.value = value;
    node.dispatchEvent({ type: "input" });
  }
  await click();
  assert.equal(sent[0]!.body.lines[0]!.amount_minor, 300000);
  assert.match(page.textContent, /B-1: differs/);
});

test("a file shows each currency, and a file that cannot be read replaces the last", async () => {
  const { page, root } = createPage();
  mountInvoices(root, {
    me: "me",
    send: async () => ({}),
  } as unknown as InvoiceOperations);
  const choose = async (text: () => Promise<string>) => {
    const file = page.querySelector(
      "[data-field-invoices]",
    ) as unknown as FakeElement & { files: unknown[] };
    file.files = [{ text }];
    file.dispatchEvent({ type: "change" });
    await settle();
  };
  const dollars = GOOD.replace("3000.50,inr", "10,usd");
  const open = GOOD.replace("3000.50,inr", ",");
  await choose(async () => [COLUMNS, GOOD, dollars, open].join("\n"));
  assert.match(
    page.textContent,
    /3 lines, together ₹3,000\.50 and USD 10\.00\. 1 without an amount\./,
  );
  await choose(async () => {
    throw new Error("moved");
  });
  assert.equal(page.querySelector("[data-send-file]"), null);
  assert.match(page.textContent, /cannot be read/);
});
