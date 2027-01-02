import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { PhoneOperations } from "./phones.ts";
import type { PhotoOperations } from "./photos.ts";

const { mountPhotos } = await import("./photos.ts");
const { mountPhones } = await import("./phones.ts");
const AT = "2026-12-24T12:00:00.000Z";
const field = (name: string, value: string, confidence = 0.95) => ({
  name,
  value,
  confidence,
});
const label = {
  photo_id: "p-1",
  model: "gemini-test",
  kind: "label",
  origin: "bot",
  outcome: "proposed",
  fields: [field("serial", "SYN-8", 0.5)],
  review: null,
};
const meter = {
  ...label,
  photo_id: "p-2",
  kind: "meter",
  origin: "page",
  fields: [field("value", "4821"), field("unit", "kWh")],
};
const session = {
  session_id: "s-1",
  version: 3,
  source_booking_id: "B-1",
  patient_ref: "P-1",
};

function reach(page: { querySelector: (s: string) => unknown }) {
  const at = (selector: string) => page.querySelector(selector) as FakeElement;
  return {
    at,
    click: async (selector: string) => {
      at(selector).click();
      await settle();
    },
    fill: (name: string, value: string) => {
      const node = at(`[data-field-${name}]`);
      node.value = value;
      node.dispatchEvent({ type: "input" });
      node.dispatchEvent({ type: "change" });
    },
    choose: async (name: string) => {
      const node = at(`[data-field-${name}]`) as unknown as {
        files: unknown[];
        dispatchEvent: (event: unknown) => void;
      };
      node.files = ["file"];
      node.dispatchEvent({ type: "change" });
      await settle();
    },
  };
}
async function setup(
  photos: unknown[],
  route = "stand_in",
  more: Record<string, unknown> = {},
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  mountPhotos(root, {
    me: "me",
    can: () => true,
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => ({ route, photos }),
    running: async () => [session],
    propose: async (input: unknown) => {
      sent.push(["propose", input]);
      return { photo: { outcome: "unreadable" } };
    },
    review: async (input: unknown) => void sent.push(["review", input]),
    record: async (input: unknown) => void sent.push(["record", input]),
    message: async (input: unknown) => {
      sent.push(["message", input]);
      return { outcome: "over_limit", text: "Five photos are the limit." };
    },
    openScan: (...input: unknown[]) => void sent.push(["scan", input]),
    ...more,
  } as unknown as PhotoOperations);
  await settle();
  return { ...reach(page), sent, text: () => page.textContent ?? "" };
}

test("a serial is confirmed for a session, and then entered by hand", async () => {
  const page = await setup([label]);
  assert.match(page.text(), /hard to read, look closely/);
  assert.match(page.text(), /Read by gemini-test\./);
  await page.click("[data-right]");
  assert.match(page.text(), /Choose the session/);
  page.fill("session", "s-1");
  page.fill("value-serial", "SYN-B");
  await page.click("[data-right]");
  assert.deepEqual(page.sent, [
    [
      "review",
      {
        key: "key",
        photo_id: "p-1",
        body: {
          reviewed_at: AT,
          decision: "confirmed",
          fields: { serial: "SYN-B" },
          session_id: "s-1",
        },
      },
    ],
    ["scan", [session, "SYN-B"]],
  ]);
});

test("a meter is saved only with its confirmed value", async () => {
  const page = await setup([meter]);
  page.fill("photo-meter", "m-1");
  await page.click("[data-right]");
  assert.deepEqual(
    page.sent.map(([name]) => name),
    ["review", "record"],
  );
  assert.deepEqual((page.sent[1]![1] as { body: unknown }).body, {
    meter_id: "m-1",
    value: "4821",
    unit: "kWh",
    captured_at: AT,
  });
});

test("a wrong or unreadable photo leaves the manual way", async () => {
  const page = await setup([meter]);
  await page.click("[data-wrong]");
  assert.equal(page.sent.length, 1);
  assert.match(page.text(), /Enter it by hand/);
  await page.choose("photo");
  assert.match(page.text(), /cannot be read. Enter it by hand/);
  await page.choose("bot-photo");
  assert.match(page.text(), /Write the number like/);
  page.fill("sender", "+919800000001");
  await page.choose("bot-photo");
  assert.match(page.text(), /The bot answers: Five photos are the limit/);
});

test("without a service there is nothing to send", async () => {
  const page = await setup([], "off");
  assert.match(page.text(), /switched off/);
  assert.equal(page.at("[data-field-photo]"), null);
  assert.equal(page.at("[data-field-bot-photo]"), null);
});

test("a manager enrols and ends a phone", async () => {
  const { page, root } = createPage();
  const sent: unknown[] = [];
  mountPhones(root, {
    me: "me",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => "key",
    read: async () => ({
      phones: [
        { phone_id: "f-1", last_digits: "001", person_id: "a", ended_at: null },
      ],
      counts: [{ outcome: "over_limit", messages: 2 }],
    }),
    enrol: async (input: unknown) => void sent.push(input),
    end: async (input: unknown) => void sent.push(input),
  } as unknown as PhoneOperations);
  await settle();
  const { at, click, fill } = reach(page);
  assert.ok(at('[data-messages="over_limit/2"]'));
  fill("number", "98000");
  await click("[data-enrol]");
  assert.equal(sent.length, 0);
  fill("number", "+91 98000 00002");
  fill("person", "b");
  await click("[data-enrol]");
  await click("[data-end-phone]");
  assert.deepEqual(sent, [
    {
      key: "key",
      body: { enrolled_at: AT, number: "+919800000002", person_id: "b" },
    },
    { key: "key", phone_id: "f-1", body: { ended_at: AT } },
  ]);
});

test("a confirmed serial opens the scan also after a second try", async () => {
  let tries = 0;
  const page = await setup([label], undefined, {
    review: async () => {
      if (!tries++) throw new Error("offline");
    },
  });
  page.fill("session", "s-1");
  page.fill("value-serial", "SYN-B");
  await page.click("[data-right]");
  assert.deepEqual(page.sent, []);
  await page.click("[data-retry]");
  assert.deepEqual(page.sent, [["scan", [session, "SYN-B"]]]);
});
