import assert from "node:assert/strict";
import test from "node:test";
import type { Shipment } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { MovesOperations } from "./moves.ts";

const { mountMoves } = await import("./moves.ts");
const AT = "2026-12-24T08:00:00.000Z";
const ward = { site_id: "s1", entity_id: "ward", name: "North ward" };
const parcel: Shipment = {
  transfer_id: "t1",
  direction: "incoming",
  other: ward,
  item_code: "DZ",
  base_unit: "each",
  lot_code: "L1",
  expiry: "2099-01-31",
  sent_at: AT,
  sent: "2",
  received: null,
  open: "2",
  open_serials: ["DZ-1", "DZ-2"],
};
const ALL = ["stock.transfer", "stock.reserve", "stock.hold"];

async function setup(
  shipments: Shipment[],
  allowed = ALL,
  changes: Partial<MovesOperations> = {},
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  const keep = (name: string) => async (input: unknown) =>
    void sent.push([name, input]);
  mountMoves(root, {
    me: "me",
    can: (action) => allowed.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    readStock: async () => ({
      as_of: AT,
      day: "2026-12-24",
      items: [
        {
          item_id: "item",
          code: "SALINE",
          base_unit: "bag",
          usable: "5",
          known_usable: "5",
          lots: [
            {
              lot_id: "lot",
              lot_code: "L9",
              expiry: "2099-01-31",
              status: "usable",
              on_hand: "5",
              reserved: "0",
              usable: "5",
            },
          ],
        },
      ],
    }),
    readBoard: async () => ({ shipments, places: [ward] }),
    readAside: async () => ({ reservations: [], holds: [] }),
    readPlan: async ({ day }) => ({
      day,
      sessions: 3,
      dialyzers_ready: 2,
      dialyzers_short: 1,
      kits: [
        {
          code: "KIT",
          revision: 1,
          lines: [
            {
              item_code: "SALINE",
              base_unit: "bag",
              needed: "6",
              usable: null,
              short: null,
            },
          ],
        },
      ],
    }),
    send: keep("send"),
    receive: keep("receive"),
    settle: keep("settle"),
    reserve: keep("reserve"),
    cancel: keep("cancel"),
    hold: keep("hold"),
    lift: keep("lift"),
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

test("a shortage is shown for the next day, and unknown is never enough", async () => {
  const page = await setup([]);
  assert.equal(page.at("[data-field-plan-day]")!.value, "2026-12-25");
  assert.ok(page.at('[data-need="dialyzers/1"]'));
  assert.ok(page.at('[data-need="SALINE/unknown"]'));
  assert.match(page.text(), /stock not known, count it/);
});

test("a parcel arrives whole or by the labels that are there", async () => {
  const page = await setup([parcel]);
  await page.click("[data-receive-part]");
  assert.match(page.text(), /Scan the label of each unit/);
  page.fill("amount-L1", "dz-2");
  await page.click("[data-receive-part]");
  await page.click("[data-receive-all]");
  assert.deepEqual(
    page.sent.map(([, input]) => (input as { body: unknown }).body),
    [
      { received_at: AT, quantity: null, serials: ["DZ-2"] },
      { received_at: AT, quantity: null, serials: ["DZ-1", "DZ-2"] },
    ],
  );
});

test("the sender settles the rest with a place and a reason", async () => {
  const rest: Shipment = {
    ...parcel,
    direction: "sent",
    received: "1",
    open: "1",
    open_serials: [],
  };
  const page = await setup([rest]);
  page.fill("amount-L1", "1");
  await page.click("[data-settle]");
  assert.equal(page.sent.length, 0);
  page.fill("outcome-L1", "lost");
  page.fill("reason-L1", "Courier lost it");
  await page.click("[data-settle]");
  assert.deepEqual(page.sent, [
    [
      "settle",
      {
        transfer_id: "t1",
        key: "key",
        body: {
          settled_at: AT,
          outcome: "lost",
          reason: "courier_lost_it",
          quantity: "1",
          serials: [],
        },
      },
    ],
  ]);
});

test("the receiver cannot settle, and a reader changes nothing", async () => {
  const short = { ...parcel, received: "1", open: "1", open_serials: ["DZ-1"] };
  const page = await setup([short]);
  assert.equal(page.at("[data-settle]"), null);
  assert.equal(page.at("[data-receive-all]"), null);
  assert.match(page.text(), /sender has to settle/);
  const reader = await setup([parcel], []);
  for (const name of ["send", "receive-all", "reserve", "hold"])
    assert.equal(reader.at(`[data-${name}]`), null);
});

test("stock is sent, reserved for a time, or held with a reason", async () => {
  const page = await setup([]);
  page.fill("send-lot", "lot");
  page.fill("send-to", "s1/ward");
  page.fill("send-quantity", "2");
  await page.click("[data-send]");
  page.fill("block-lot", "lot");
  await page.click("[data-hold]");
  page.fill("block-quantity", "1");
  await page.click("[data-reserve]");
  page.fill("block-lot", "lot");
  page.fill("block-reason", "Recall");
  await page.click("[data-hold]");
  assert.deepEqual(page.sent, [
    [
      "send",
      {
        key: "key",
        body: {
          sent_at: AT,
          lot_id: "lot",
          to_site_id: "s1",
          to_entity_id: "ward",
          quantity: "2",
          serials: [],
        },
      },
    ],
    [
      "reserve",
      {
        key: "key",
        body: {
          reserved_at: AT,
          lot_id: "lot",
          quantity: "1",
          source_ref: "key",
          expires_at: "2026-12-25T08:00:00.000Z",
        },
      },
    ],
    [
      "hold",
      { lot_id: "lot", key: "key", body: { held_at: AT, reason: "recall" } },
    ],
  ]);
});

test("the needs of one day are never shown under another day", async () => {
  let answer: (() => void) | undefined;
  const page = await setup([], ALL, {
    readPlan: async ({ day }) => {
      if (day !== "2026-12-25")
        await new Promise<void>((resolve) => (answer = resolve));
      return {
        day,
        sessions: day === "2026-12-25" ? 3 : 4,
        dialyzers_ready: 2,
        dialyzers_short: 1,
        kits: [],
      };
    },
  });
  assert.match(page.text(), /3 sessions/);
  page.fill("plan-day", "2026-12-26");
  assert.doesNotMatch(page.text(), /3 sessions/);
  answer!();
  await settle();
  assert.match(page.text(), /4 sessions/);
  page.fill("plan-day", "");
  assert.doesNotMatch(page.text(), /4 sessions/);
});

test("the chosen place stays the same when the list of places changes", async () => {
  let places = [ward];
  const page = await setup([], ALL, {
    readBoard: async () => ({ shipments: [], places }),
  });
  page.fill("send-lot", "lot");
  page.fill("send-to", "s1/ward");
  page.fill("send-quantity", "2");
  places = [{ site_id: "s0", entity_id: "a", name: "A new place" }, ward];
  await page.click("[data-look]");
  await page.click("[data-send]");
  const [, sent] = page.sent[0] as [string, { body: { to_site_id: string } }];
  assert.equal(sent.body.to_site_id, "s1");
});
