import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ScanOperations } from "./types.ts";

const { mountScan } = await import("./scan.ts");

const lost = () => Promise.reject(new Error("Connection lost"));
const recorded = {
  use_id: "use-1",
  serial: "DZ-OLD",
  ownership: "OPERATOR",
  use_no: 1,
  max_uses: 5,
  capture: "barcode",
  verification: "operator_label",
  components: [],
  movements: [],
};
const kit = (id: string, quantity: string) => ({
  recipe_id: id,
  code: id,
  revision: 1,
  components: [
    {
      line: 1,
      item_id: "item-BL",
      item_code: "BL",
      base_unit: "each",
      quantity,
    },
  ],
});

function setup(changes: Partial<Record<keyof ScanOperations, unknown>> = {}) {
  let keys = 0;
  const operations = {
    sessionId: "session-1",
    sessionVersion: 2,
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => "2026-12-01T08:00:00Z",
    readKits: async () => ({ kits: [kit("three", "3"), kit("one", "1")] }),
    readSerial: async ({ serial }: { serial: string }) => ({
      serial_id: "serial-id",
      serial,
      owner: "OPERATOR",
      state: "AVAILABLE",
      version: 4,
      uses: 0,
      max_uses: 5,
      in_use: false,
    }),
    findLots: async () => ({
      lots: [
        {
          lot_id: "lot-1",
          lot_code: "L-7",
          item_id: "item-BL",
          item_code: "BL",
          base_unit: "each",
        },
      ],
    }),
    readUse: async () => {
      throw { status: 404, detail: { code: "use_not_recorded" } };
    },
    ...changes,
  } as unknown as ScanOperations;
  const { root, page } = createPage();
  const dispose = mountScan(root, operations);
  const seen = (name: string) => page.querySelector(`[data-${name}]`);
  const find = (name: string): FakeElement => {
    const node = seen(name);
    assert.ok(node, `${name} is missing`);
    return node;
  };
  const scan = async (name: string, value: string): Promise<void> => {
    find(name).value = value;
    find(name).dispatchEvent({ type: "keydown", key: "Enter" });
    await settle();
  };
  const click = async (name: string): Promise<void> => {
    find(name).click();
    await settle();
  };
  const choose = (name: string, value: string): void => {
    find(name).value = value;
    find(name).dispatchEvent({ type: "change" });
  };
  const record = async (): Promise<void> => {
    await scan("scan-serial-input", "DZ-1");
    await scan("scan-lot-input", "L-7");
    await click("scan-add-component");
    await click("scan-submit");
  };
  return { page, seen, find, scan, click, choose, record, dispose };
}

test("a receipt that is not there yet does not open the form", async () => {
  const { find, click, record, page } = setup({
    recordUse: lost,
    readReceipt: async () => {
      throw { status: 404, detail: { code: "not_found" } };
    },
  });
  await settle();
  await record();
  await click("scan-check-receipt");
  assert.match(page.textContent, /may still be working/);
  assert.equal(find("scan-serial-input").disabled, true);
  assert.equal(find("scan-remove-component").disabled, true);
  assert.equal(find("scan-submit").disabled, false);
});

test("an unanswered recording survives leaving the screen", async () => {
  const sent: unknown[] = [];
  const operations = {
    unanswered: new Map(),
    recordUse: (input: unknown) => {
      sent.push(input);
      return sent.length === 1 ? new Promise(() => {}) : lost();
    },
  };
  const first = setup(operations);
  await settle();
  await first.record();
  first.dispose();
  const other = setup({ ...operations, sessionId: "session-2" });
  await settle();
  assert.equal(other.seen("scan-check-receipt"), null);
  other.dispose();
  const second = setup(operations);
  await settle();
  assert.equal(second.find("scan-serial-input").disabled, true);
  await second.click("scan-submit");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
});

test("after a saved replacement the old dialyzer is not shown as the record", async () => {
  let reads = 0;
  const { seen, find, click, page, scan } = setup({
    readUse: async () => {
      if (++reads === 2) throw new Error("Connection lost");
      return reads === 1
        ? recorded
        : {
            ...recorded,
            replacements: [{ serial: "DZ-1", reason: "clotted" }],
          };
    },
    replaceDialyzer: lost,
    readReceipt: async () => ({ event_id: "event-2" }),
  });
  await settle();
  await click("scan-replace");
  await scan("scan-serial-input", "DZ-1");
  find("scan-replace-reason").value = "clotted";
  find("scan-replace-reason").dispatchEvent({ type: "input" });
  await click("scan-submit");
  await click("scan-check-receipt");
  assert.equal(seen("recorded-use-id"), null);
  assert.equal(seen("scan-replace-reason"), null);
  assert.match(page.textContent, /is saved, but cannot be shown now/);
  assert.equal(find("scan-submit").disabled, true);
  await click("scan-read-use");
  find('scan-replacement="DZ-1"');
});

test("another kit brings its own quantities", async () => {
  const { find, seen, choose, scan, click, page } = setup();
  await settle();
  await scan("scan-lot-input", "L-7");
  assert.equal(find("scan-component-qty").value, "3");
  choose("scan-recipe-select", "one");
  assert.equal(find("scan-component-qty").value, "1");
  await click("scan-add-component");
  choose("scan-recipe-select", "three");
  // What was added before was planned for it.
  assert.equal(seen("scan-remove-component"), null);
  assert.match(page.textContent, /Add the lots again/);
});

test("a dialyzer from a photo never counts as a scan", async () => {
  const sent: { body: { capture: string; capture_reason: string } }[] = [];
  const { page, scan, click } = setup({
    serial: "DZ-1",
    recordUse: (input: (typeof sent)[number]) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  const look = page
    .querySelectorAll("button")
    .find((one: FakeElement) => one.textContent === "Lookup serial");
  assert.ok(look);
  look.click();
  await settle();
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  await click("scan-submit");
  assert.equal(sent[0]?.body.capture, "manual");
  assert.equal(sent[0]?.body.capture_reason, "photo_of_the_label");
});

test("a recording sent during the session can be sent again after its end", async () => {
  const sent: unknown[] = [];
  const operations = {
    unanswered: new Map(),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
    readReceipt: async () => {
      throw { status: 404, detail: { code: "not_found" } };
    },
  };
  const first = setup(operations);
  await settle();
  await first.record();
  first.dispose();
  const second = setup({ ...operations, sessionVersion: 3, ended: true });
  await settle();
  await second.click("scan-check-receipt");
  await second.click("scan-submit");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
});

test("a slow read never brings back the dialyzer before the replacement", async () => {
  let slow: (use: unknown) => void = () => {};
  let reads = 0;
  const unanswered = new Map();
  const operations = {
    unanswered,
    readUse: () => {
      reads += 1;
      if (reads === 1) return Promise.resolve(recorded);
      if (reads === 2) return new Promise((resolve) => (slow = resolve));
      return Promise.resolve({ ...recorded, serial: "DZ-NEW" });
    },
    replaceDialyzer: lost,
    readReceipt: async () => ({ event_id: "event-2" }),
  };
  const first = setup(operations);
  await settle();
  await first.click("scan-replace");
  await first.scan("scan-serial-input", "DZ-NEW");
  first.find("scan-replace-reason").value = "clotted";
  first.find("scan-replace-reason").dispatchEvent({ type: "input" });
  await first.click("scan-submit");
  first.dispose();
  const second = setup(operations);
  await settle();
  await second.click("scan-check-receipt");
  assert.match(second.page.textContent, /DZ-NEW/);
  slow(recorded);
  await settle();
  assert.match(second.page.textContent, /DZ-NEW/);
  assert.doesNotMatch(second.page.textContent, /DZ-OLD/);
});

test("a dialyzer from before the screen was left is not called the present one", async () => {
  let reads = 0;
  const operations = {
    unanswered: new Map(),
    readUse: () => (++reads === 1 ? Promise.resolve(recorded) : lost()),
    replaceDialyzer: lost,
  };
  const first = setup(operations);
  await settle();
  await first.click("scan-replace");
  await first.scan("scan-serial-input", "DZ-NEW");
  first.find("scan-replace-reason").value = "clotted";
  first.find("scan-replace-reason").dispatchEvent({ type: "input" });
  await first.click("scan-submit");
  first.dispose();
  const second = setup(operations);
  await settle();
  assert.equal(second.seen("recorded-use-id"), null);
  assert.match(second.page.textContent, /not known/);
  // What has no answer can still be sent again.
  assert.equal(second.find("scan-submit").disabled, false);
});

test("without an answer no dialyzer is shown as the one on record", async () => {
  const operations = {
    unanswered: new Map(),
    readUse: async () => recorded,
    replaceDialyzer: lost,
  };
  const first = setup(operations);
  await settle();
  first.find("recorded-use-id");
  await first.click("scan-replace");
  await first.scan("scan-serial-input", "DZ-1");
  first.find("scan-replace-reason").value = "clotted";
  first.find("scan-replace-reason").dispatchEvent({ type: "input" });
  await first.click("scan-submit");
  assert.equal(first.seen("recorded-use-id"), null);
  assert.match(first.page.textContent, /not known which dialyzer is on record/);
  first.dispose();
  // Also when somebody comes back to it.
  const second = setup(operations);
  await settle();
  assert.equal(second.seen("recorded-use-id"), null);
});

test("the time of a use says which clock it means", async () => {
  const { find } = setup();
  await settle();
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  assert.ok(find("scan-zone").textContent.includes(zone));
  assert.match(find("scan-zone").textContent, /UTC[+-]\d\d:\d\d/);
});

test("a time that is not complete never becomes the time now", async () => {
  const sent: unknown[] = [];
  const { find, record, click, page } = setup({
    recordUse: async (input: unknown) => {
      sent.push(input);
      throw new Error("Connection lost");
    },
  });
  await settle();
  // The browser gives no value and no event for half a time.
  Object.assign(find("scan-used-at"), { validity: { badInput: true } });
  await record();
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /was not complete/);
  await click("scan-submit");
  assert.equal(sent.length, 1);
});

test("half a time that was removed is not found again in the old field", async () => {
  const sent: unknown[] = [];
  const { find, click, scan, page } = setup({
    recordUse: async (input: unknown) => {
      sent.push(input);
      throw new Error("Connection lost");
    },
  });
  await settle();
  await scan("scan-serial-input", "DZ-1");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  // Emptying the field is what ends half a time in a browser.
  const validity = { badInput: true };
  Object.defineProperty(find("scan-used-at"), "value", {
    get: () => "",
    set: () => (validity.badInput = false),
  });
  Object.assign(find("scan-used-at"), { validity });
  await click("scan-submit");
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /was not complete/);
  await click("scan-submit");
  assert.equal(sent.length, 1);
});

test("a time that came twice needs a choice, and one that never came is refused", async () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const sent: Array<{ body: { occurred_at: string } }> = [];
    const { find, record, click, choose, page } = setup({
      recordUse: async (input: (typeof sent)[0]) => {
        sent.push(input);
        throw new Error("Connection lost");
      },
    });
    await settle();
    const enter = (value: string) => {
      find("scan-used-at").value = value;
      find("scan-used-at").dispatchEvent({ type: "input" });
    };
    enter("2026-03-08T02:30");
    await record();
    assert.equal(sent.length, 0);
    assert.match(page.textContent, /did not exist/);
    enter("2026-11-01T01:30");
    await click("scan-submit");
    assert.equal(sent.length, 0);
    assert.match(page.textContent, /came twice/);
    choose("scan-which-time", "2026-11-01T06:30:00.000Z");
    await click("scan-submit");
    assert.equal(sent[0]!.body.occurred_at, "2026-11-01T06:30:00.000Z");
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test("a time shows the zone that counts on its own day", async () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const { typedZone } = await import("../shell/zone.ts");
    assert.match(typedZone("2026-07-01T10:00"), /UTC-04:00$/);
    assert.match(typedZone("2026-12-01T10:00"), /UTC-05:00$/);
    // Both, when the clocks go back.
    assert.match(typedZone("2026-11-01T01:30"), /UTC-04:00 or .*UTC-05:00$/);
    assert.match(typedZone(""), /^America/);
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test("a session that ended meanwhile does not say that nothing was saved", async () => {
  const keys: string[] = [];
  const { click, record, find } = setup({
    recordUse: async ({ key }: { key: string }) => {
      keys.push(key);
      throw { status: 401, detail: { code: "login_required", retry: "never" } };
    },
  });
  await settle();
  await record();
  assert.equal(find("scan-serial-input").disabled, true);
  await click("scan-submit");
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
});

test("supplies of another kit wait for a decision, whatever else is wrong", async () => {
  const sent: { body: { kit: { components: unknown[] } | null } }[] = [];
  const { find, seen, scan, click, choose, page } = setup({
    readUse: async () => recorded,
    replaceDialyzer: (input: (typeof sent)[number]) => {
      sent.push(input);
      return Promise.reject(
        sent.length === 1
          ? { status: 409, detail: { code: "wrong_patient", retry: "never" } }
          : new Error("Connection lost"),
      );
    },
  });
  await settle();
  await click("scan-replace");
  await scan("scan-serial-input", "DZ-1");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  // The same lot can stand on two lines.
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  find("scan-replace-reason").value = "clotted";
  find("scan-replace-reason").dispatchEvent({ type: "input" });
  await click("scan-submit");
  assert.equal(sent.length, 1);
  choose("scan-recipe-select", "one");
  assert.match(find("scan-leftover").textContent, /BL · lot L-7/);
  await scan("scan-serial-input", "DZ-2");
  await click("scan-submit");
  // Without a decision, the stock of that lot would never be deducted.
  assert.equal(sent.length, 1);
  assert.match(page.textContent, /added before/);
  // Added again, it is settled.
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  // Another scan of the lot can be another pack, so it settles none of them.
  assert.equal(page.querySelectorAll("[data-scan-leftover-out]").length, 2);
  await click("scan-leftover-again");
  assert.equal(page.querySelectorAll("[data-scan-remove-component]").length, 2);
  await click("scan-leftover-out");
  assert.equal(seen("scan-leftover"), null);
  choose("scan-recipe-select", "three");
  await click("scan-leftover-out");
  await click("scan-leftover-out");
  assert.equal(seen("scan-leftover"), null);
  await click("scan-submit");
  assert.equal(sent.length, 2);
  assert.equal(sent[1]!.body.kit, null);
});

test("a second pack of a lot never takes the place of one that failed", async () => {
  let online = false;
  const { find, seen, scan, click, page } = setup({
    findLots: async () => {
      if (!online) throw new Error("Connection lost");
      return {
        lots: [
          {
            lot_id: "lot-1",
            lot_code: "L-7",
            item_id: "item-BL",
            item_code: "BL",
            base_unit: "each",
          },
        ],
      };
    },
  });
  await settle();
  await scan("scan-lot-input", "L-7");
  online = true;
  await scan("scan-lot-input", "L-7");
  assert.equal(seen("scan-add-component"), null);
  await click("scan-lot-again");
  await click("scan-add-component");
  // The second one has its turn now.
  assert.equal(find("scan-component-qty").value, "3");
  await click("scan-add-component");
  assert.equal(page.querySelectorAll("[data-scan-remove-component]").length, 2);
  assert.equal(seen("scan-lot-again"), null);
});

test("supplies that were scanned before the record was known are not forgotten", async () => {
  let known: (use: unknown) => void = () => {};
  const sent: { body: { kit: { components: unknown[] } | null } }[] = [];
  const { find, seen, scan, click, page } = setup({
    readUse: () => new Promise((resolve) => (known = resolve)),
    replaceDialyzer: (input: (typeof sent)[number]) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  await scan("scan-lot-input", "L-7");
  await scan("scan-lot-input", "L-7");
  known(recorded);
  await settle();
  await click("scan-replace");
  await scan("scan-serial-input", "DZ-1");
  find("scan-replace-reason").value = "clotted";
  find("scan-replace-reason").dispatchEvent({ type: "input" });
  await click("scan-submit");
  assert.equal(sent.length, 0);
  // The one that was found and the one that waited still have their turn.
  await click("scan-add-component");
  await click("scan-add-component");
  await click("scan-leftover-again");
  assert.equal(seen("scan-leftover"), null);
  // Leaving the replacement needs a decision about each of them too.
  await click("scan-keep");
  assert.match(page.textContent, /Lots are still listed/);
  assert.ok(seen("scan-replace-reason"));
  await click("scan-submit");
  assert.equal(sent[0]!.body.kit!.components.length, 3);
});

test("supplies of a saved recording are not asked about again", async () => {
  const { find, seen, record, click } = setup({
    recordUse: async () => ({
      use: recorded,
      session: { version: 3 },
      receipt: { event_id: "event-1" },
    }),
    replaceDialyzer: lost,
  });
  await settle();
  await record();
  find("recorded-use-id");
  assert.equal(seen("scan-remove-component"), null);
  await click("scan-replace");
  assert.equal(seen("scan-leftover"), null);
  await click("scan-keep");
  assert.equal(seen("scan-replace-reason"), null);
});

test("supplies that were added stay when somebody leaves the screen", async () => {
  const versions: number[] = [];
  const operations = {
    unanswered: new Map(),
    findLots: ({ code }: { code: string }) =>
      code === "slow"
        ? new Promise(() => {})
        : Promise.resolve({
            lots: [
              {
                lot_id: "lot-1",
                lot_code: code,
                item_id: "item-BL",
                item_code: "BL",
                base_unit: "each",
              },
            ],
          }),
  };
  const first = setup(operations);
  await settle();
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  await first.scan("scan-lot-input", "slow");
  first.dispose();
  const other = setup({ ...operations, sessionId: "session-2" });
  await settle();
  assert.equal(other.seen("scan-remove-component"), null);
  other.dispose();
  const second = setup({
    ...operations,
    serial: "DZ-PHOTO",
    sessionVersion: 3,
    recordUse: (input: { version: number }) => {
      versions.push(input.version);
      return lost();
    },
  });
  await settle();
  assert.ok(second.seen("scan-remove-component"));
  assert.ok(second.seen("scan-lot-again"));
  assert.equal(second.find("scan-serial-input").disabled, false);
  // The dialyzer and the state of the session are the ones of now.
  assert.equal(second.find("scan-serial-input").value, "DZ-PHOTO");
  await second.click("scan-leave-out");
  second.dispose();
  const third = setup({
    ...operations,
    sessionVersion: 3,
    recordUse: (input: { version: number }) => {
      versions.push(input.version);
      return lost();
    },
  });
  await settle();
  await third.scan("scan-serial-input", "DZ-1");
  await third.click("scan-submit");
  assert.deepEqual(versions, [3]);
  third.dispose();
  const fourth = setup({ ...operations, unanswered: new Map() });
  await settle();
  await fourth.scan("scan-lot-input", "L-7");
  await fourth.click("scan-leave-out");
  fourth.dispose();
});

test("supplies that are scanned while a recording waits here are kept", async () => {
  const operations = {
    unanswered: new Map(),
    waitsHere: () => true,
    watchHere: () => () => {},
  };
  const first = setup(operations);
  await settle();
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  first.dispose();
  const second = setup({ ...operations, waitsHere: () => false });
  await settle();
  assert.ok(second.seen("scan-remove-component"));
});

test("a lot that is added again stays the one that was opened", async () => {
  const other = kit("tubes", "1");
  other.components[0]!.item_id = "item-AVF";
  other.components[0]!.item_code = "AVF";
  const one = (id: string, item: string) => ({
    lot_id: `lot-${item}`,
    lot_code: id,
    item_id: `item-${item}`,
    item_code: item,
    base_unit: "each",
  });
  let copy = false;
  const { page, find, seen, scan, click, choose } = setup({
    readKits: async () => ({ kits: [kit("three", "3"), other] }),
    // Two items have the same printed code. The copy on the tablet knows one of them.
    findLots: async ({ code }: { code: string }) => ({
      lots: copy ? [one(code, "AVF")] : [one(code, "BL"), one(code, "AVF")],
    }),
  });
  await settle();
  await scan("scan-lot-input", "L-7");
  choose("scan-lot-match", "lot-BL");
  await click("scan-add-component");
  choose("scan-recipe-select", "tubes");
  copy = true;
  // Another lot that is not decided yet comes first, and nothing is lost.
  await scan("scan-lot-input", "L-8");
  await click("scan-leftover-again");
  assert.match(find("scan-leftover").textContent, /BL · lot L-7/);
  assert.match(page.textContent, /L-8 was not added/);
  await click("scan-leave-out");
  await click("scan-leftover-again");
  assert.equal(seen("scan-leftover"), null);
  assert.equal(find("scan-component-qty").value, "");
  find("scan-component-qty").value = "1";
  find("scan-component-qty").dispatchEvent({ type: "input" });
  await click("scan-add-component");
  // It is not in this kit, so it needs its place there.
  assert.equal(seen("scan-remove-component"), null);
  assert.match(page.textContent, /not in the kit/);
});

test("a lot of another kit that needs a reason is looked up again", async () => {
  const other = kit("tubes", "1");
  other.components[0]!.item_id = "item-AVF";
  other.components[0]!.item_code = "AVF";
  const { seen, scan, click, choose } = setup({
    readKits: async () => ({ kits: [kit("three", "3"), other] }),
  });
  await settle();
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  choose("scan-recipe-select", "tubes");
  await click("scan-leftover-again");
  assert.equal(seen("scan-leftover"), null);
  assert.equal(seen("scan-remove-component"), null);
  assert.ok(seen("scan-add-component"));
});

test("a recording that another window keeps here is shown at once", async () => {
  let waits = false;
  let moved = () => {};
  const { page } = setup({
    waitsHere: () => waits,
    watchHere: (changed: () => void) => ((moved = changed), () => {}),
  });
  await settle();
  assert.match(page.textContent, /No accepted use recorded/);
  waits = true;
  moved();
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  assert.match(page.textContent, /Do not enter it again/);
});

test("the record is asked for once at a time", async () => {
  const answers: { yes: (use: unknown) => void; no: (e: unknown) => void }[] =
    [];
  const missing = { status: 404, detail: { code: "use_not_recorded" } };
  const { find, page, seen } = setup({
    readUse: () =>
      new Promise((yes, no) => {
        answers.push({ yes, no });
      }),
  });
  answers[0]!.no(new Error("Connection lost"));
  await settle();
  const again = find("scan-read-use");
  again.click();
  again.click();
  assert.equal(answers.length, 2);
  assert.equal(seen("scan-read-use"), null);
  answers[1]!.no(missing);
  await settle();
  assert.match(page.textContent, /No accepted use recorded/);
});

test("a use that was read is never replaced by an older look that found none", async () => {
  const answers: { yes: (use: unknown) => void; no: (e: unknown) => void }[] =
    [];
  let waits = true;
  let moved = () => {};
  const { page } = setup({
    waitsHere: () => waits,
    watchHere: (changed: () => void) => ((moved = changed), () => {}),
    readUse: () =>
      new Promise((yes, no) => {
        answers.push({ yes, no });
      }),
  });
  waits = false;
  moved();
  answers[0]!.yes(recorded);
  await settle();
  answers[1]!.no({ status: 404, detail: { code: "use_not_recorded" } });
  await settle();
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  answers[2]!.yes(recorded);
  await settle();
  assert.match(page.textContent, /DZ-OLD/);
});

test("another recording that waits here takes no unanswered replacement away", async () => {
  const sent: unknown[] = [];
  let waits = false;
  const operations = {
    unanswered: new Map(),
    waitsHere: () => waits,
    readUse: async () => recorded,
    replaceDialyzer: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  };
  const first = setup(operations);
  await settle();
  await first.click("scan-replace");
  await first.scan("scan-serial-input", "DZ-NEW");
  first.find("scan-replace-reason").value = "clotted";
  first.find("scan-replace-reason").dispatchEvent({ type: "input" });
  await first.click("scan-submit");
  waits = true;
  first.dispose();
  waits = false;
  const second = setup(operations);
  await settle();
  await second.click("scan-submit");
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
});

test("a kit that was replaced meanwhile is chosen again", async () => {
  const sent: unknown[] = [];
  let kits = [kit("rev-1", "3")];
  const operations = {
    unanswered: new Map(),
    readKits: async () => ({ kits }),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  };
  const first = setup(operations);
  await settle();
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  first.dispose();
  kits = [kit("rev-2", "1"), kit("three", "3")];
  const second = setup(operations);
  await settle();
  assert.ok(second.seen("scan-leftover"));
  assert.equal(second.find("scan-recipe-select").value, "");
  second.dispose();
  // As long as the kits are not read, nobody knows whether this one still counts.
  const early = setup({ ...operations, readKits: () => new Promise(() => {}) });
  await early.scan("scan-serial-input", "DZ-1");
  assert.equal(early.find("scan-submit").disabled, true);
  early.dispose();
  const third = setup(operations);
  await settle();
  await third.scan("scan-serial-input", "DZ-1");
  assert.equal(third.find("scan-submit").disabled, true);
  third.choose("scan-recipe-select", "rev-2");
  await third.click("scan-leftover-again");
  await third.click("scan-submit");
  assert.equal(
    (sent[0] as { body: { kit: { recipe_id: string } } }).body.kit.recipe_id,
    "rev-2",
  );
});

test("a restored kit is not recorded before the kits are read", async () => {
  let ready: (value: unknown) => void = () => {};
  const operations = { unanswered: new Map(), recordUse: lost };
  const first = setup(operations);
  await settle();
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  first.dispose();
  const second = setup({
    ...operations,
    readKits: () => new Promise((resolve) => (ready = resolve)),
  });
  await second.scan("scan-serial-input", "DZ-1");
  assert.ok(second.seen("scan-remove-component"));
  assert.equal(second.find("scan-submit").disabled, true);
  ready({ kits: [kit("three", "3")] });
  await settle();
  assert.equal(second.find("scan-submit").disabled, false);
});

test("a refused repeat is not corrected with a kit that nobody read again", async () => {
  let refuse = false;
  let sent = 0;
  const operations = {
    unanswered: new Map(),
    recordUse: () => {
      sent += 1;
      return refuse
        ? Promise.reject({
            status: 409,
            detail: { code: "lot_expired", retry: "never" },
          })
        : lost();
    },
  };
  const first = setup(operations);
  await settle();
  await first.record();
  first.dispose();
  refuse = true;
  const second = setup({ ...operations, readKits: lost });
  await settle();
  await second.click("scan-submit");
  assert.equal(sent, 2);
  await second.click("scan-remove-component");
  await second.scan("scan-serial-input", "DZ-1");
  await second.scan("scan-lot-input", "L-7");
  await second.click("scan-add-component");
  assert.equal(second.find("scan-submit").disabled, true);
});

test("a replacement that was not sent begins again with the present dialyzer", async () => {
  let read: (use: unknown) => void = () => {};
  const operations = {
    unanswered: new Map(),
    readUse: async (): Promise<unknown> => recorded,
    replaceDialyzer: lost,
  };
  const first = setup(operations);
  await settle();
  await first.click("scan-replace");
  first.find("scan-replace-reason").value = "clotted";
  first.find("scan-replace-reason").dispatchEvent({ type: "input" });
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  first.dispose();
  const second = setup({
    ...operations,
    readUse: () => new Promise((resolve) => (read = resolve)),
  });
  await settle();
  assert.equal(second.seen("scan-replace-reason"), null);
  assert.ok(second.seen("scan-remove-component"));
  read({ ...recorded, serial: "DZ-B" });
  await settle();
  assert.match(second.page.textContent, /DZ-B/);
  await second.click("scan-replace");
  assert.equal(second.find("scan-replace-reason").value, "");
  assert.ok(second.seen("scan-leftover"));
});

test("a reason for one dialyzer never counts for the next one", async () => {
  const sent: { body: { replaces?: string } }[] = [];
  const next = { ...recorded, serial: "DZ-B", reason: "leaked" };
  let changed = false;
  const { find, seen, scan, click, page } = setup({
    readUse: async () =>
      changed ? { ...recorded, replacements: [next] } : recorded,
    replaceDialyzer: (input: (typeof sent)[number]) => {
      sent.push(input);
      changed = true;
      return Promise.reject({
        status: 409,
        detail: { code: "dialyzer_changed", retry: "after_refresh" },
      });
    },
  });
  await settle();
  await click("scan-replace");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  await scan("scan-serial-input", "DZ-1");
  find("scan-replace-reason").value = "clotted";
  find("scan-replace-reason").dispatchEvent({ type: "input" });
  await click("scan-submit");
  assert.equal(sent[0]!.body.replaces, "DZ-OLD");
  assert.match(page.textContent, /Another dialyzer was recorded meanwhile/);
  find('scan-replacement="DZ-B"');
  // It begins again, and the supplies are still there.
  assert.equal(seen("scan-replace-reason"), null);
  assert.ok(seen("scan-remove-component"));
  await click("scan-replace");
  await click("scan-leftover-again");
  await scan("scan-serial-input", "DZ-1");
  find("scan-replace-reason").value = "leaked";
  find("scan-replace-reason").dispatchEvent({ type: "input" });
  await click("scan-submit");
  assert.equal(sent[1]!.body.replaces, "DZ-B");
});

test("kits from the copy on this tablet are read again before anything is sent", async () => {
  const sent: unknown[] = [];
  let answer: () => Promise<unknown> = async () => ({
    kits: [kit("rev-1", "3")],
    copied: true,
  });
  const { find, seen, scan, click, choose } = setup({
    readKits: () => answer(),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  await scan("scan-serial-input", "DZ-1");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  answer = async () => ({ kits: [kit("rev-2", "1")] });
  await click("scan-submit");
  assert.equal(sent.length, 0);
  assert.ok(seen("scan-leftover"));
  choose("scan-recipe-select", "rev-2");
  await click("scan-leftover-again");
  await click("scan-submit");
  assert.equal(sent.length, 1);

  // Without a connection the copy is all there is, and the entry is kept here.
  const offline = setup({
    readKits: async () => ({ kits: [kit("rev-1", "3")], copied: true }),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  await offline.record();
  // An old kit can plan another amount, so somebody says what was opened.
  assert.equal(sent.length, 1);
  assert.match(offline.find("scan-copied-kit").textContent, /BL, lot L-7: 3/);
  await offline.click("scan-copied-right");
  assert.equal(sent.length, 2);
  assert.equal(find("scan-submit").disabled, false);
});

test("a lot that is scanned while the kits are read again is looked up", async () => {
  const sent: unknown[] = [];
  let answer: (value: unknown) => void = () => {};
  let asked = 0;
  const copied = { kits: [kit("rev-1", "3")], copied: true };
  const { seen, scan, click } = setup({
    readKits: () =>
      ++asked === 1
        ? Promise.resolve(copied)
        : new Promise((resolve) => (answer = resolve)),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  });
  await settle();
  await scan("scan-serial-input", "DZ-1");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  await click("scan-submit");
  await scan("scan-lot-input", "L-7");
  answer(copied);
  await settle();
  assert.equal(sent.length, 0);
  assert.ok(seen("scan-add-component"));
});

test("a use that an earlier question found late is still shown", async () => {
  const answers: { yes: (use: unknown) => void; no: (why: unknown) => void }[] =
    [];
  let waits = true;
  let changed: () => void = () => {};
  const { seen, page } = setup({
    waitsHere: () => waits,
    watchHere: (act: () => void) => {
      changed = act;
      return () => {};
    },
    readUse: () =>
      new Promise((yes, no) => {
        answers.push({ yes, no });
      }),
  });
  await settle();
  waits = false;
  changed();
  answers[1]!.no({ status: 404, detail: { code: "use_not_recorded" } });
  await settle();
  // The first question reached the server after another tablet had recorded it.
  answers[0]!.yes(recorded);
  await settle();
  assert.equal(answers.length, 3);
  answers[2]!.yes(recorded);
  await settle();
  assert.match(page.textContent, /DZ-OLD/);
  assert.ok(seen("scan-replace") ?? /use-1|DZ-OLD/.test(page.textContent));
  assert.equal(answers.length, 3);
});

test("kits that were read a while ago are read again before anything is sent", async () => {
  const sent: unknown[] = [];
  let time = Date.parse("2026-12-01T08:00:00Z");
  for (const reads of ["newer", "nothing"]) {
    let answer = async (): Promise<unknown> => ({ kits: [kit("rev-1", "3")] });
    const { find, seen, scan, click } = setup({
      now: () => new Date(time).toISOString(),
      readKits: () => answer(),
      recordUse: (input: unknown) => {
        sent.push(input);
        return lost();
      },
    });
    await settle();
    await scan("scan-serial-input", "DZ-1");
    await scan("scan-lot-input", "L-7");
    await click("scan-add-component");
    time += 61_000;
    answer = async () =>
      reads === "newer" ? { kits: [kit("rev-2", "1")] } : lost();
    await click("scan-submit");
    assert.equal(sent.length, 0, reads);
    if (reads === "newer") assert.ok(seen("scan-leftover"));
    else {
      find("scan-copied-kit");
      await click("scan-copied-right");
      assert.equal(sent.length, 1);
    }
  }
});

test("a dialyzer that another answer contradicts is not shown as the present one", async () => {
  const answers: { yes: (use: unknown) => void; no: (why: unknown) => void }[] =
    [];
  let waits = true;
  let changed: () => void = () => {};
  const { seen, page } = setup({
    replaceDialyzer: lost,
    waitsHere: () => waits,
    watchHere: (act: () => void) => {
      changed = act;
      return () => {};
    },
    readUse: () =>
      new Promise((yes, no) => {
        answers.push({ yes, no });
      }),
  });
  await settle();
  waits = false;
  changed();
  answers[1]!.yes(recorded);
  await settle();
  assert.ok(seen("scan-replace"));
  answers[0]!.yes({ ...recorded, serial: "DZ-B" });
  await settle();
  assert.doesNotMatch(page.textContent, /DZ-OLD/);
  answers[2]!.no(new Error("Connection lost"));
  await settle();
  assert.doesNotMatch(page.textContent, /DZ-OLD/);
  assert.equal(seen("scan-replace"), null);
});

test("half a time is still known after somebody leaves the screen", async () => {
  const sent: unknown[] = [];
  const operations = {
    unanswered: new Map(),
    recordUse: (input: unknown) => {
      sent.push(input);
      return lost();
    },
  };
  const first = setup(operations);
  await settle();
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  // The browser says nothing about it, and nothing is drawn again before leaving.
  Object.assign(first.find("scan-used-at"), { validity: { badInput: true } });
  first.dispose();
  const second = setup(operations);
  await settle();
  await second.scan("scan-serial-input", "DZ-1");
  await second.click("scan-submit");
  assert.equal(sent.length, 0);
  assert.match(second.page.textContent, /time was not complete/);
});

test("the time of a replacement that was not sent is not lost", async () => {
  const operations = {
    unanswered: new Map(),
    readUse: async () => recorded,
    replaceDialyzer: lost,
  };
  for (const lots of [true, false]) {
    const first = setup(operations);
    await settle();
    await first.click("scan-replace");
    first.find("scan-used-at").value = "2026-12-01T06:30";
    first.find("scan-used-at").dispatchEvent({ type: "input" });
    if (lots) {
      await first.scan("scan-lot-input", "L-7");
      await first.click("scan-add-component");
    }
    first.dispose();
    const second = setup(operations);
    await settle();
    await second.click("scan-replace");
    assert.equal(second.find("scan-used-at").value, "2026-12-01T06:30");
    await second.click("scan-keep");
    if (lots) await second.click("scan-leftover-out");
    if (lots) await second.click("scan-keep");
    second.dispose();
    assert.equal(operations.unanswered.size, 0);
  }
});

test("the time of a saved use is not taken over by the next dialyzer", async () => {
  const { find, scan, click } = setup({
    replaceDialyzer: lost,
    recordUse: async () => ({
      use: recorded,
      session: { version: 3 },
      receipt: { event_id: "event-1" },
    }),
  });
  await settle();
  await scan("scan-serial-input", "DZ-1");
  await scan("scan-lot-input", "L-7");
  await click("scan-add-component");
  find("scan-used-at").value = "2026-12-01T06:30";
  find("scan-used-at").dispatchEvent({ type: "input" });
  await click("scan-submit");
  await click("scan-replace");
  assert.equal(find("scan-used-at").value, "");
});

test("the reason for one serial is not kept for another one", async () => {
  const { find, scan } = setup({ serial: "DZ-PHOTO" });
  await settle();
  await scan("scan-serial-input", "DZ-PHOTO");
  assert.equal(find("scan-capture-reason").value, "Photo of the label");
  // Typed by hand, with a mistake that is taken out again.
  for (const value of ["DZ-12", "DZ-1"]) {
    find("scan-serial-input").value = value;
    find("scan-serial-input").dispatchEvent({ type: "input" });
  }
  await scan("scan-serial-input", "DZ-1");
  assert.equal(find("scan-capture-reason").value, "");
});

test("a code that replaces the one from a photo does not keep its reason", async () => {
  const { find, scan } = setup({ serial: "DZ-PHOTO" });
  await settle();
  find("scan-serial-input").value = "DZ-OTHER-1";
  find("scan-serial-input").dispatchEvent({ type: "input" });
  await scan("scan-serial-input", "DZ-OTHER-1");
  assert.equal(find("scan-capture-reason").value, "");
});

test("a lot that could not be looked up is named, also with others waiting", async () => {
  let fail: () => void = () => {};
  const { find, scan } = setup({
    findLots: () =>
      new Promise((_, no) => (fail = () => no(new Error("Connection lost")))),
  });
  await settle();
  await scan("scan-lot-input", "LOT-A");
  await scan("scan-lot-input", "LOT-B");
  fail();
  await settle();
  assert.match(find("scan-kit-problem").textContent, /LOT-A/);
  assert.match(find("scan-leave-out").textContent, /LOT-A/);
  assert.doesNotMatch(find("scan-leave-out").textContent, /LOT-B/);
});

test("a new command after a refused repeat has the version of now", async () => {
  const versions: number[] = [];
  const unanswered = new Map();
  let answer: () => Promise<never> = lost;
  const operations = {
    unanswered,
    recordUse: (input: { version: number }) => {
      versions.push(input.version);
      return answer();
    },
  };
  const first = setup(operations);
  await settle();
  await first.scan("scan-serial-input", "DZ-1");
  await first.scan("scan-lot-input", "L-7");
  await first.click("scan-add-component");
  await first.click("scan-submit");
  first.dispose();
  const second = setup({ ...operations, sessionVersion: 3 });
  await settle();
  answer = () =>
    Promise.reject({ status: 409, detail: { code: "stale_version" } });
  await second.click("scan-submit");
  await second.scan("scan-serial-input", "DZ-1");
  await second.click("scan-submit");
  // The repeat is the same command, and the next one is new.
  assert.deepEqual(versions, [2, 2, 3]);
});
