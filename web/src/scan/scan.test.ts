import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ScanOperations, UseRequest } from "./types.ts";

const { mountScan } = await import("./scan.ts");

const serial = {
  serial_id: "serial-id",
  serial: "DZ-1",
  owner: "OPERATOR",
  state: "AVAILABLE",
  version: 4,
  uses: 0,
  max_uses: 5,
  in_use: false,
};
const lot = (id: string, item: string) => ({
  lot_id: `lot-${id}`,
  lot_code: "L-7",
  item_id: `item-${item}`,
  item_code: item,
  base_unit: "each",
  expiry: null,
  labelled: false,
});
const recorded = {
  use_id: "use-1",
  serial: "DZ-1",
  ownership: "OPERATOR",
  use_no: 1,
  max_uses: 5,
  capture: "barcode",
  verification: "operator_label",
  components: [],
  movements: [],
};

type Sent = { key: string; version: number; body: UseRequest };

function setup(changes: Partial<Record<keyof ScanOperations, unknown>> = {}) {
  const sent: Sent[] = [];
  let keys = 0;
  const operations = {
    sessionId: "session-1",
    sessionVersion: 2,
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => "2026-12-01T08:00:00Z",
    readKits: async () => ({
      kits: [
        {
          recipe_id: "recipe-1",
          code: "KIT",
          revision: 1,
          components: [
            {
              line: 1,
              item_id: "item-BL",
              item_code: "BL",
              base_unit: "each",
              quantity: "1",
            },
          ],
        },
      ],
    }),
    readSerial: async () => serial,
    findLots: async ({ code }: { code: string }) => ({
      lots:
        code === "both"
          ? [lot("1", "BL"), lot("2", "AVF")]
          : [code === "other" ? lot("2", "AVF") : lot("1", "BL")],
    }),
    readUse: async () => {
      throw { status: 404, detail: { code: "use_not_recorded" } };
    },
    recordUse: async (input: Sent) => {
      sent.push(input);
      return {
        use: recorded,
        session: { version: 3 },
        receipt: { event_id: "event-1" },
      };
    },
    ...changes,
  } as unknown as ScanOperations;
  const { root, page } = createPage();
  const dispose = mountScan(root, operations);
  const find = (selector: string): FakeElement => {
    const node = page.querySelector(`[${selector}]`);
    assert.ok(node, `${selector} is missing`);
    return node;
  };
  const scan = async (selector: string, value: string): Promise<void> => {
    const input = find(selector);
    input.value = value;
    input.dispatchEvent({ type: "keydown", key: "Enter" });
    await settle();
  };
  const choose = (selector: string, value: string): void => {
    const node = find(selector);
    node.value = value;
    node.dispatchEvent({ type: "change" });
  };
  const type = (selector: string, value: string): void => {
    const node = find(selector);
    node.value = value;
    node.dispatchEvent({ type: "input" });
  };
  return { root, page, find, scan, choose, type, sent, dispose };
}

test("a lot code shared by two items waits for a choice", async () => {
  const { find, scan, choose } = setup();
  await settle();
  await scan("data-scan-lot-input", "both");
  assert.equal(find("data-scan-add-component").disabled, true);
  choose("data-scan-lot-match", "lot-1");
  assert.equal(find("data-scan-add-component").disabled, false);
});

test("an item outside the kit names the planned item it replaced", async () => {
  const { find, scan, choose, type, page, sent } = setup();
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "other");
  type("data-scan-component-qty", "1");
  find("data-scan-add-component").click();
  assert.match(page.textContent, /Choose the planned item/);

  choose("data-scan-substituted-for", "item-BL");
  type("data-scan-substitution-reason", "Out of stock");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  const [line] = sent[0].body.kit.components;
  assert.equal(line.lot_id, "lot-2");
  assert.equal(line.substituted_for, "item-BL");
  assert.equal(line.substitution_reason, "out_of_stock");
});

test("a planned item is not recorded as a substitution", async () => {
  const { page, scan } = setup();
  await settle();
  await scan("data-scan-lot-input", "planned");
  assert.equal(page.querySelector("[data-scan-substituted-for]"), null);
});

test("a component scanned by mistake can be removed", async () => {
  const { find, scan, sent } = setup();
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  assert.equal(find("data-scan-submit").disabled, false);
  find("data-scan-remove-component").click();
  assert.equal(find("data-scan-submit").disabled, true);
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent[0].body.kit.components.length, 1);
});

test("a lost reply is retried with the same key and content", async () => {
  const sent: Sent[] = [];
  let fail: (error: Error) => void = () => {};
  const { find, scan, page } = setup({
    recordUse: (input: Sent) => {
      sent.push(input);
      return new Promise((_, reject) => (fail = reject));
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  for (const tag of ["input", "select", "button"])
    for (const node of page.querySelectorAll(tag))
      assert.equal(node.disabled, true, `${tag} stays usable while recording`);
  fail(new Error("Connection lost"));
  await settle();
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
});

test("a session with a recorded use shows it and takes no second one", async () => {
  const { find, scan } = setup({ readUse: async () => recorded });
  await settle();
  find("data-recorded-use-id");
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, true);
});

test("the keyboard focus survives a redraw", async () => {
  const { find, page } = setup();
  await settle();
  find("data-scan-capture-mode").focus();
  find("data-scan-capture-mode").value = "manual";
  find("data-scan-capture-mode").dispatchEvent({ type: "change" });
  assert.ok(
    page.ownerDocument.activeElement === find("data-scan-capture-mode"),
  );
});

test("a refused lot can be replaced and recorded", async () => {
  const sent: Sent[] = [];
  const { find, scan, page } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [lot(code, "BL")],
    }),
    recordUse: async (input: Sent) => {
      sent.push(input);
      if (sent.length === 1)
        throw {
          status: 409,
          detail: { code: "lot_expired", fields: ["kit.components.0"] },
        };
      return {
        use: recorded,
        session: { version: 3 },
        receipt: { event_id: "event-1" },
      };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.equal(find("data-scan-submit").disabled, true);

  await scan("data-scan-lot-input", "another");
  assert.match(page.textContent, /lot_expired/);
  find("data-scan-remove-component").click();
  find("data-scan-add-component").click();
  assert.doesNotMatch(page.textContent, /lot_expired/);
  assert.equal(find("data-scan-submit").disabled, false);
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 2);
  assert.notEqual(sent[1].key, sent[0].key);
  find("data-recorded-use-id");
});

test("changing the kit never lifts the stop on another patient's dialyzer", async () => {
  const { find, scan, page } = setup({
    recordUse: async () => {
      throw { status: 409, detail: { code: "wrong_patient" } };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  assert.match(page.textContent, /belongs to another patient/);
  assert.equal(find("data-scan-submit").disabled, true);
});

test("a code typed while the screen still loads is kept, and then cleared", async () => {
  let answer: (value: unknown) => void = () => undefined;
  const { find, scan } = setup({
    readKits: () => new Promise((resolve) => (answer = resolve)),
    readSerial: async () => {
      throw { status: 404, detail: { code: "not_found" } };
    },
  });
  for (const name of ["data-scan-serial-input", "data-scan-lot-input"]) {
    const field = find(name);
    field.value = "HALF";
    field.dispatchEvent({ type: "input" } as never);
  }
  answer({ kits: [] });
  await settle();
  assert.equal(find("data-scan-serial-input").value, "HALF");
  assert.equal(find("data-scan-lot-input").value, "HALF");
  // A refused code must not stay in front of the next one.
  await scan("data-scan-serial-input", "DZ-404");
  assert.equal(find("data-scan-serial-input").value, "");
});

test("a pasted code cannot count as a scan", async () => {
  const { find, scan, page } = setup();
  await settle();
  const input = find("data-scan-serial-input");
  input.value = "DZ-1";
  input.dispatchEvent({ type: "input", inputType: "insertFromPaste" } as never);
  await scan("data-scan-serial-input", "DZ-1");
  find("data-scan-typed");
  find("data-scan-capture-reason");
  // The next one comes from the scanner.
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(page.querySelector("[data-scan-typed]"), null);
  assert.equal(page.querySelector("[data-scan-capture-reason]"), null);
});

test("a replaced dialyzer needs a scan and a reason, and no whole kit", async () => {
  const swapped: unknown[] = [];
  const next = {
    serial: "SYN-2",
    use_no: 1,
    max_uses: 1,
    ownership: "FIRST",
    capture: "barcode",
    reason: "clotted",
    occurred_at: "2026-12-01T08:00:00Z",
  };
  const { page, find, scan, type, sent } = setup({
    readUse: async () => recorded,
    readSerial: async () => ({ ...serial, serial: "SYN-2" }),
    replaceDialyzer: async (input: unknown) => {
      swapped.push(input);
      return {
        use: { ...recorded, replacements: [next] },
        session: { version: 2 },
        receipt: { event_id: "event-2" },
      };
    },
  });
  await settle();
  find("data-scan-replace").click();
  await scan("data-scan-serial-input", "SYN-2");
  find("data-scan-submit").click();
  await settle();
  assert.equal(swapped.length, 0);
  assert.match(page.textContent, /Say why/);
  type("data-scan-replace-reason", "clotted");
  find("data-scan-submit").click();
  await settle();
  assert.deepEqual(swapped, [
    {
      session_id: "session-1",
      key: "key-1",
      version: 2,
      body: {
        occurred_at: "2026-12-01T08:00:00Z",
        serial: "SYN-2",
        serial_version: serial.version,
        capture: "barcode",
        capture_reason: null,
        byo_check: null,
        reason: "clotted",
        // The one that was on record when somebody chose to replace it.
        replaces: "DZ-1",
        kit: null,
      },
    },
  ]);
  assert.equal(sent.length, 0);
  assert.equal(
    find("data-scan-replacement").getAttribute("data-scan-replacement"),
    "SYN-2",
  );
  // The form is closed again, so nothing is recorded by accident.
  assert.equal(page.querySelector("[data-scan-replace-reason]"), null);
  assert.equal(find("data-scan-submit").disabled, true);
});

test("an expired dialyzer stays stopped when the kit changes", async () => {
  const { find, scan, page } = setup({
    recordUse: async () => {
      throw {
        status: 409,
        detail: { code: "lot_expired", fields: ["serial"] },
      };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-remove-component").click();
  assert.match(page.textContent, /lot_expired/);
  assert.equal(find("data-scan-submit").disabled, true);
});

test("a new code in the field drops the dialyzer looked up before it", async () => {
  const { find, scan, type, page, sent } = setup();
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  assert.equal(find("data-scan-submit").disabled, false);
  type("data-scan-serial-input", "DZ-2");
  assert.equal(page.querySelector("[data-scan-serial-view]"), null);
  assert.equal(find("data-scan-serial-input").value, "DZ-2");
  assert.equal(find("data-scan-submit").disabled, true);
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
});

test("a use that cannot be read is not called missing", async () => {
  let reads = 0;
  const { find, page } = setup({
    readUse: async () => {
      if (++reads === 1) throw new Error("Connection lost");
      return recorded;
    },
  });
  await settle();
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  assert.match(page.textContent, /not known/);
  find("data-scan-read-use").click();
  await settle();
  find("data-recorded-use-id");
});

test("an unanswered recording cannot be changed before it is settled", async () => {
  const sent: Sent[] = [];
  let known = false;
  const { find, scan, page } = setup({
    recordUse: async (input: Sent) => {
      sent.push(input);
      throw new Error("Connection lost");
    },
    readReceipt: async () => {
      if (!known) throw new Error("Connection lost");
      throw { status: 404, detail: { code: "not_found" } };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.equal(find("data-scan-serial-input").disabled, true);
  assert.equal(find("data-scan-remove-component").disabled, true);
  assert.equal(find("data-scan-submit").disabled, false);
  // No answer about the receipt settles nothing.
  find("data-scan-check-receipt").click();
  await settle();
  assert.equal(find("data-scan-serial-input").disabled, true);
  known = true;
  find("data-scan-check-receipt").click();
  await settle();
  // Neither does a missing one, because the first try can still be running.
  assert.match(page.textContent, /The server does not have it yet/);
  assert.equal(find("data-scan-serial-input").disabled, true);
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 2);
});

test("a use found after the session ended needs the time it happened", async () => {
  const { find, scan, type, page, sent } = setup({ ended: true });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /when this dialyzer was used/i);
  type("data-scan-used-at", "2026-11-30T09:30");
  find("data-scan-submit").click();
  await settle();
  assert.equal(
    sent[0].body.occurred_at,
    new Date("2026-11-30T09:30").toISOString(),
  );
});

test("a quantity is the planned one or one that staff entered", async () => {
  const { find, scan, type, choose, page } = setup({
    readKits: async () => ({
      kits: [
        {
          recipe_id: "recipe-1",
          code: "KIT",
          revision: 1,
          components: [
            {
              line: 1,
              item_id: "item-BL",
              item_code: "BL",
              base_unit: "each",
              quantity: "0.5",
            },
          ],
        },
      ],
    }),
  });
  await settle();
  await scan("data-scan-lot-input", "planned");
  assert.equal(find("data-scan-component-qty").value, "0.5");
  type("data-scan-component-qty", "");
  find("data-scan-add-component").click();
  assert.equal(page.querySelector("[data-scan-remove-component]"), null);
  assert.match(page.textContent, /Enter the quantity/);
  type("data-scan-component-qty", "3");
  find("data-scan-add-component").click();
  // The next item does not inherit it.
  await scan("data-scan-lot-input", "both");
  choose("data-scan-lot-match", "lot-2");
  assert.equal(find("data-scan-component-qty").value, "");
  choose("data-scan-lot-match", "lot-1");
  assert.equal(find("data-scan-component-qty").value, "0.5");
});

test("a use that the server took from this tablet is never called missing", async () => {
  let waits = true;
  let moved = () => {};
  let reads = 0;
  const { page } = setup({
    waitsHere: () => waits,
    watchHere: (changed: () => void) => ((moved = changed), () => {}),
    readUse: async () => {
      if (++reads === 1)
        throw { status: 404, detail: { code: "use_not_recorded" } };
      throw new Error("Connection lost");
    },
  });
  await settle();
  // It can have reached the server although no answer came back.
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  assert.match(page.textContent, /not known/);
  waits = false;
  moved();
  await settle();
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  assert.match(page.textContent, /not known/);
});

test("a code from a photo that somebody corrects was entered by hand", async () => {
  const { find, scan, page } = setup({ serial: "DZ-7" });
  await settle();
  const input = find("data-scan-serial-input");
  input.value = "DZ-";
  input.dispatchEvent({ type: "input" });
  input.value = "DZ-1";
  input.dispatchEvent({ type: "input" });
  await scan("data-scan-serial-input", "DZ-1");
  find("data-scan-typed");
  // A scan in its place is a scan.
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(page.querySelector("[data-scan-typed]"), null);
});

test("a repeat that is accepted after its receipt leaves nothing locked", async () => {
  let accept: (value: unknown) => void = () => {};
  let tries = 0;
  let reads = 0;
  let known: (value: unknown) => void = () => {};
  const { find, scan, page } = setup({
    recordUse: () =>
      ++tries === 1
        ? Promise.reject(new Error("Connection lost"))
        : new Promise((resolve) => (accept = resolve)),
    readReceipt: () => new Promise((resolve) => (known = resolve)),
    replaceDialyzer: async () => ({}),
    readUse: async () => {
      if (++reads === 1)
        throw { status: 404, detail: { code: "use_not_recorded" } };
      if (reads === 2) throw new Error("Connection lost");
      return recorded;
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  find("data-scan-check-receipt").click();
  find("data-scan-submit").click();
  known({ event_id: "event-1" });
  await settle();
  // The receipt alone does not say whether it counted.
  assert.match(page.textContent, /not known yet whether it counted/);
  accept({
    use: recorded,
    session: { version: 3 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  find("data-recorded-use-id");
  assert.doesNotMatch(page.textContent, /not known/);
  find("data-scan-replace").click();
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, false);
});

test("a problem with a component never hides why the dialyzer is stopped", async () => {
  const { find, scan, type, page } = setup({
    recordUse: async () => {
      throw {
        status: 409,
        detail: { code: "lot_expired", fields: ["serial"] },
      };
    },
    findLots: async ({ code }: { code: string }) => {
      if (code === "broken") throw new Error("Connection lost");
      if (code === "none") return { lots: [] };
      return { lots: [code === "other" ? lot("2", "AVF") : lot("1", "BL")] };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  const both = (problem: RegExp): void => {
    assert.match(page.textContent, problem);
    assert.match(page.textContent, /lot_expired/);
    assert.equal(
      find("data-scan-error").getAttribute("data-scan-error"),
      "hard-stop",
    );
    assert.equal(find("data-scan-submit").disabled, true);
  };
  await scan("data-scan-lot-input", "other");
  find("data-scan-add-component").click();
  both(/Enter the quantity/);
  type("data-scan-component-qty", "1");
  find("data-scan-add-component").click();
  both(/Choose the planned item/);
  find("data-scan-leave-out").click();
  await scan("data-scan-lot-input", "none");
  both(/Unknown lot code/);
  find("data-scan-leave-out").click();
  await scan("data-scan-lot-input", "broken");
  both(/./);
  assert.ok(find("data-scan-kit-problem"));
  find("data-scan-leave-out").click();
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  both(/./);
  assert.equal(page.querySelector("[data-scan-kit-problem]"), null);
});

test("the reason for one substitution never goes on to another lot", async () => {
  const { find, scan, choose, type, page } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [lot(code, code)],
    }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "AVF");
  choose("data-scan-substituted-for", "item-BL");
  type("data-scan-substitution-reason", "Out of stock");
  find("data-scan-leave-out").click();
  await scan("data-scan-lot-input", "TUBE");
  type("data-scan-component-qty", "1");
  find("data-scan-add-component").click();
  assert.match(page.textContent, /Choose the planned item/);
  assert.equal(page.querySelector("[data-scan-remove-component]"), null);
});

test("a list of kits that fails late never hides why the dialyzer is stopped", async () => {
  let fail: (reason: unknown) => void = () => {};
  const { find, scan, page } = setup({
    unanswered: new Map([
      [
        "session-1",
        {
          kits: [],
          selectedRecipeId: "recipe-1",
          serial,
          replacing: true,
          replaceReason: "clotted",
          components: [],
          capture: "barcode",
          pendingKey: "key-old",
          pendingOccurredAt: "2026-12-01T08:00:00Z",
          lastError: "No answer came.",
          lastErrorRetry: "same_key",
        },
      ],
    ]),
    readKits: () => new Promise((_, reject) => (fail = reject)),
    recordUse: async () => {
      throw { status: 409, detail: { code: "wrong_patient" } };
    },
  });
  await settle();
  find("data-scan-submit").click();
  await settle();
  assert.match(page.textContent, /belongs to another patient/);
  fail(new Error("Connection lost"));
  await settle();
  assert.match(page.textContent, /belongs to another patient/);
  assert.equal(
    find("data-scan-error").getAttribute("data-scan-error"),
    "hard-stop",
  );
  assert.ok(find("data-scan-kits-unread"));
  await scan("data-scan-serial-input", "DZ-2");
  assert.ok(find("data-scan-kits-unread"));
});

test("a recording kept on the tablet may be on the server already", async () => {
  const { find, scan, page } = setup({
    recordUse: async () => ({ saved_here: true }),
  });
  await settle();
  assert.match(page.textContent, /No accepted use recorded/);
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.doesNotMatch(page.textContent, /No accepted use recorded/);
  assert.match(page.textContent, /not known/);
});

test("a late answer to a repeat never replaces what was read after the receipt", async () => {
  let reads = 0;
  let sent = 0;
  let late: (value: unknown) => void = () => {};
  let receipt: (value: unknown) => void = () => {};
  const { find, scan, page } = setup({
    recordUse: () => {
      if (++sent === 1) throw new Error("Connection lost");
      return new Promise((resolve) => (late = resolve));
    },
    readReceipt: () => new Promise((resolve) => (receipt = resolve)),
    readUse: async () => {
      if (++reads === 1)
        throw { status: 404, detail: { code: "use_not_recorded" } };
      return { ...recorded, use_id: "use-new", serial: "DZ-NEW" };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  find("data-scan-check-receipt").click();
  find("data-scan-submit").click();
  receipt({ event_id: "event-1" });
  await settle();
  assert.match(page.textContent, /DZ-NEW/);
  late({
    use: { ...recorded, serial: "DZ-OLD" },
    session: { version: 3 },
    receipt: { event_id: "event-1" },
  });
  await settle();
  assert.match(page.textContent, /DZ-NEW/);
  assert.doesNotMatch(page.textContent, /DZ-OLD/);
});

test("a late answer to a repeat never replaces what the screen read by itself", async () => {
  // The first read is still on its way, or it is there already.
  for (const early of [true, false]) {
    let reads = 0;
    let first: (value: unknown) => void = () => {};
    let late: (value: unknown) => void = () => {};
    let sent = 0;
    const newest = { ...recorded, use_id: "use-new", serial: "DZ-NEW" };
    const { find, scan, page } = setup({
      recordUse: () => {
        if (++sent === 1) throw new Error("Connection lost");
        return new Promise((resolve) => (late = resolve));
      },
      readUse: () => {
        if (++reads === 1) return new Promise((resolve) => (first = resolve));
        return Promise.resolve(newest);
      },
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent, 2);
    if (early) first(newest);
    await settle();
    late({
      use: { ...recorded, serial: "DZ-OLD" },
      session: { version: 3 },
      receipt: { event_id: "event-1" },
    });
    await settle();
    assert.match(page.textContent, /DZ-NEW/);
    assert.doesNotMatch(page.textContent, /DZ-OLD/);
  }
});

test("an entry that waits here is never said to be here only", async () => {
  const { find } = setup({ waitsHere: () => true });
  await settle();
  const text = find("data-scan-saved-here").textContent;
  assert.doesNotMatch(text, /only/);
  assert.match(text, /not known/);
});

test("a lot that was not added is settled before the use is recorded", async () => {
  // Found but without an amount, not known at all, or typed and never looked up.
  for (const code of ["other", "none", "half"]) {
    const { find, scan, type, sent, page } = setup({
      findLots: async ({ code }: { code: string }) => ({
        lots:
          code === "none"
            ? []
            : [code === "other" ? lot("2", "AVF") : lot("1", "BL")],
      }),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    if (code === "half") type("data-scan-lot-input", "L-9");
    else await scan("data-scan-lot-input", code);
    if (code === "other") find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 0, code);
    assert.match(page.textContent, /was not added/);
    find("data-scan-leave-out").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 1, code);
    assert.equal(sent[0]!.body.kit!.components.length, 1);
  }
});

test("removing another lot does not settle one that is unknown", async () => {
  const { find, scan } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: code === "none" ? [] : [lot("1", "BL")],
    }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  for (let n = 0; n < 2; n++) {
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
  }
  await scan("data-scan-lot-input", "none");
  find("data-scan-remove-component").click();
  find("data-scan-leave-out");
});

test("a code that is still in the field has its turn after the lot that is added", async () => {
  const { find, scan, type, sent } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [lot(code === "L-9" ? "9" : "1", "BL")],
    }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  type("data-scan-lot-input", "L-9");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-remove-component");
  assert.equal(find("data-scan-lot-input").value, "");
  // It was opened too, so nothing is recorded before somebody decides about it.
  assert.match(find("data-scan-leave-out").textContent, /L-9/);
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.deepEqual(
    sent[0]!.body.kit!.components.map((one) => one.lot_id),
    ["lot-1", "lot-9"],
  );
});

test("the next lot waits until the last one is added or left out", async () => {
  for (const code of ["other", "none", "lost"]) {
    const asked: string[] = [];
    const { find, scan, sent, page } = setup({
      findLots: async ({ code }: { code: string }) => {
        asked.push(code);
        if (code === "lost") throw new Error("Connection lost");
        return {
          lots:
            code === "none"
              ? []
              : [code === "other" ? lot("2", "AVF") : lot("1", "BL")],
        };
      },
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", code);
    if (code === "other") find("data-scan-add-component").click();
    await scan("data-scan-lot-input", "planned");
    assert.deepEqual(asked, [code]);
    assert.match(page.textContent, new RegExp(`${code}.*was not added`));
    assert.equal(find("data-scan-lot-input").value, "");
    // Only the button tries it again. A scan would be another pack.
    const tries = code === "other" ? [code] : [code, code];
    if (code !== "other") find("data-scan-lot-again").click();
    await settle();
    assert.deepEqual(asked, tries);
    // The other one was scanned already, so it comes next by itself.
    find("data-scan-leave-out").click();
    await settle();
    assert.deepEqual(asked, [...tries, "planned"]);
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 0);
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent[0]!.body.kit!.components.length, 1, code);
  }
});

test("a lot scanned too early is not forgotten when the one before it is added", async () => {
  const { find, scan, type, sent, page } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [{ ...lot(code, "BL"), lot_code: code }],
    }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  for (const code of ["A", "B", "C", "B"])
    await scan("data-scan-lot-input", code);
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  find("data-scan-lot-match");
  // Leaving out the lot that is shown takes nothing else away.
  type("data-scan-lot-input", "half");
  find("data-scan-leave-out").click();
  await settle();
  assert.equal(find("data-scan-lot-input").value, "half");
  type("data-scan-lot-input", "");
  find("data-scan-add-component").click();
  await settle();
  // B was scanned twice, and only a person knows why.
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  find("data-scan-leave-out").click();
  assert.equal(find("data-scan-lot-input").focused, true);
  await settle();
  find("data-scan-submit").click();
  await settle();
  assert.deepEqual(
    sent[0]!.body.kit!.components.map((one) => one.lot_id),
    ["lot-A", "lot-C"],
  );
  assert.equal(page.querySelector("[data-scan-leave-out]"), null);
});

test("two items with the same lot code are both kept", async () => {
  const { find, scan, choose, sent } = setup({
    findLots: async () => ({ lots: [lot("1", "BL"), lot("3", "BL")] }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "both");
  choose("data-scan-lot-match", "lot-1");
  await scan("data-scan-lot-input", "both");
  assert.equal(find("data-scan-add-component").disabled, false);
  find("data-scan-add-component").click();
  await settle();
  choose("data-scan-lot-match", "lot-3");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.deepEqual(
    sent[0]!.body.kit!.components.map((one) => one.lot_id),
    ["lot-1", "lot-3"],
  );
});

test("a dialyzer that another tablet recorded meanwhile is shown as the one on record", async () => {
  for (const code of ["same_dialyzer", "before_recorded_use", "lot_expired"]) {
    let reads = 0;
    const next = {
      serial: "SYN-2",
      use_no: 1,
      max_uses: 1,
      ownership: "FIRST",
      capture: "barcode",
      reason: "clotted",
      occurred_at: "2026-12-01T08:00:00Z",
    };
    const { page, find, scan, type } = setup({
      readUse: async () =>
        ++reads === 1 ? recorded : { ...recorded, replacements: [next] },
      readSerial: async () => ({ ...serial, serial: "SYN-2" }),
      replaceDialyzer: async () => {
        throw {
          status: 409,
          detail: { code, retry: "never", fields: ["serial"] },
        };
      },
    });
    await settle();
    find("data-scan-replace").click();
    await scan("data-scan-serial-input", "SYN-2");
    type("data-scan-replace-reason", "clotted");
    find("data-scan-submit").click();
    await settle();
    assert.equal(reads, 2);
    assert.equal(
      find("data-scan-replacement").getAttribute("data-scan-replacement"),
      "SYN-2",
    );
    // Its supplies are deducted only if they were recorded with it.
    if (code === "same_dialyzer")
      assert.match(page.textContent, /on record already.*supplies/);
  }
});

test("codes that are scanned faster than the server answers are all kept", async () => {
  const answers: (() => void)[] = [];
  const slow = <T>(value: T) =>
    new Promise<T>((resolve) => answers.push(() => resolve(value)));
  const { find, scan, type, sent, page } = setup({
    readSerial: () => slow(serial),
    findLots: ({ code }: { code: string }) =>
      slow({ lots: [{ ...lot(code, "BL"), lot_code: code }] }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  // One while the dialyzer is looked up, and two while the first lot is.
  assert.equal(find("data-scan-lot-input").disabled, false);
  // A scanner types into whatever has the focus.
  assert.equal(find("data-scan-lot-input").focused, true);
  await scan("data-scan-lot-input", "A");
  answers.shift()!();
  await settle();
  assert.equal(find("data-scan-lot-input").disabled, false);
  await scan("data-scan-lot-input", "B");
  await scan("data-scan-lot-input", "B");
  assert.match(find("data-scan-lots-next").textContent, /B, B/);
  type("data-scan-lot-input", "C-ha");
  answers.shift()!();
  await settle();
  // Half a code in the field survives the answer.
  assert.equal(find("data-scan-lot-input").value, "C-ha");
  type("data-scan-lot-input", "");
  for (let n = 0; n < 3; n++) {
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 0);
    find("data-scan-add-component").click();
    answers.shift()?.();
    await settle();
  }
  assert.equal(page.querySelector("[data-scan-lots-next]"), null);
  find("data-scan-submit").click();
  await settle();
  assert.deepEqual(
    sent[0]!.body.kit!.components.map((one) => one.lot_id),
    ["lot-A", "lot-B", "lot-B"],
  );
});

test("a refused dialyzer takes no lot away that is scanned after it", async () => {
  for (const refused of ["unknown", "held", "none queued"]) {
    const answers: (() => void)[] = [];
    const { find, scan, type } = setup({
      readSerial: () =>
        new Promise((resolve, reject) =>
          answers.push(() =>
            refused === "held"
              ? resolve({ ...serial, state: "HELD" })
              : reject({ status: 404, detail: { code: "unknown_serial" } }),
          ),
        ),
      findLots: () => new Promise(() => {}),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    if (refused === "none queued") type("data-scan-lot-input", "LOT-");
    else await scan("data-scan-lot-input", "A");
    answers[0]!();
    await settle();
    // A is looked up now, or half a code is on its way.
    const field = find("data-scan-lot-input");
    assert.deepEqual([field.disabled, field.focused], [false, true], refused);
    assert.equal(find("data-scan-serial-input").focused, false);
  }
});

test("the start of a queued lookup never empties the field under a scanner", async () => {
  let answer: () => void = () => {};
  const { root, find, scan, type } = setup({
    readSerial: () =>
      new Promise((resolve) => (answer = () => resolve(serial))),
    findLots: () => new Promise(() => {}),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "A");
  type("data-scan-lot-input", "12");
  // A browser moves the caret to the start as soon as the text is gone.
  const drawn: string[] = [];
  const target = root as unknown as FakeElement;
  const draw = target.replaceChildren.bind(target);
  target.replaceChildren = (...nodes) => {
    draw(...nodes);
    drawn.push(find("data-scan-lot-input").value);
  };
  answer();
  await settle();
  assert.ok(drawn.length > 1);
  assert.deepEqual([...new Set(drawn)], ["12"]);
});

test("a serial is judged by when its keys were pressed", async () => {
  for (const gap of [180, 8]) {
    const { find, scan, page } = setup();
    await settle();
    const input = find("data-scan-serial-input");
    for (let n = 1; n <= 4; n++) {
      input.dispatchEvent({
        type: "keydown",
        key: "x",
        timeStamp: n * gap,
      } as never);
      input.value = "DZ-1".slice(0, n);
      input.dispatchEvent({ type: "input", inputType: "insertText" } as never);
    }
    await scan("data-scan-serial-input", "DZ-1");
    assert.equal(!!page.querySelector("[data-scan-typed]"), gap === 180);
  }
});

test("a photographed code that is typed again was not scanned", async () => {
  const { find, scan } = setup({ serial: "DZ" });
  await settle();
  const input = find("data-scan-serial-input");
  for (const [value, inputType] of [
    ["D", "deleteContentBackward"],
    ["DZ", "insertText"],
  ] as const) {
    input.value = value;
    input.dispatchEvent({ type: "input", inputType });
  }
  await scan("data-scan-serial-input", "DZ");
  find("data-scan-typed");
});

test("a dialyzer that was recorded is no longer shown as it was before", async () => {
  for (const here of [false, true]) {
    const { find, scan, page, sent } = setup(
      here ? { recordUse: async () => ({ saved_here: true }) } : {},
    );
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    find("data-scan-serial-view");
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    await settle();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, here ? 0 : 1);
    assert.equal(page.querySelector("[data-scan-remove-component]"), null);
    assert.equal(page.querySelector("[data-scan-serial-view]"), null);
  }
});

test("the only match in the copy on this tablet still needs a choice", async () => {
  const { find, scan, choose, page } = setup({
    findLots: async () => ({ lots: [lot("1", "BL")], copied: true }),
  });
  await settle();
  await scan("data-scan-lot-input", "L-7");
  // Another item with this code can be missing in the copy.
  assert.equal(find("data-scan-add-component").disabled, true);
  assert.match(page.textContent, /may not know every lot/);
  choose("data-scan-lot-match", "lot-1");
  assert.equal(find("data-scan-component-qty").value, "1");
  assert.equal(find("data-scan-add-component").disabled, false);
  assert.doesNotMatch(page.textContent, /may not know every lot/);
});

test("a dialyzer that was sent without an answer is not shown as it was before", async () => {
  const unanswered = new Map();
  const changes = {
    unanswered,
    recordUse: async () => {
      throw new Error("Connection lost");
    },
  };
  const { find, scan, dispose } = setup(changes);
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  assert.match(find("data-scan-serial-view").textContent, /AVAILABLE/);
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  const shown = [find("data-scan-serial-view").textContent];
  dispose();
  const later = setup({ ...changes, readUse: async () => recorded });
  await settle();
  shown.push(later.find("data-scan-serial-view").textContent);
  for (const text of shown) {
    assert.match(text, /DZ-1/);
    assert.doesNotMatch(text, /AVAILABLE|Uses/);
  }
});

test("a treatment that ends on this tablet needs the time of the use", async () => {
  let over = false;
  let changed = () => {};
  const { find, scan, sent, page } = setup({
    endedHere: () => over,
    watchHere: (act: () => void) => ((changed = act), () => {}),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  assert.match(page.textContent, /When it was used, if not now/);
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  over = true;
  changed();
  assert.match(page.textContent, /When this dialyzer was used/);
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /Enter when this dialyzer was used/);
});

test("a dialyzer looks available only while the server has just said so", async () => {
  let answer = (): void => {};
  const { find, scan } = setup({
    recordUse: () =>
      new Promise((_, refuse) => {
        answer = () =>
          refuse({ status: 409, detail: { code: "serial_unavailable" } });
      }),
  });
  await settle();
  const shown = () => find("data-scan-serial-view");
  await scan("data-scan-serial-input", "DZ-1");
  assert.match(shown().textContent, /AVAILABLE/);
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  const seen = [[shown().textContent, shown().className]];
  answer();
  await settle();
  seen.push([shown().textContent, shown().className]);
  const copy = setup({ readSerial: async () => ({ ...serial, copied: true }) });
  await settle();
  await copy.scan("data-scan-serial-input", "DZ-1");
  const old = copy.find("data-scan-serial-view");
  assert.match(old.textContent, /copy on this tablet/);
  seen.push([old.textContent, old.className]);
  for (const [text, look] of seen) {
    assert.match(text!, /DZ-1/);
    assert.doesNotMatch(text!, /AVAILABLE|Uses/);
    assert.doesNotMatch(look!, /banner-ok/);
  }
  // Another look says how it is now.
  await scan("data-scan-serial-input", "DZ-1");
  assert.match(shown().textContent, /AVAILABLE/);
});

test("a dialyzer that was refused for good stays refused", async () => {
  for (const code of [
    "wrong_patient",
    "uses_exhausted",
    "reuse_not_approved",
    "lot_expired",
    "lot_expiry_unknown",
  ]) {
    const sent: unknown[] = [];
    // This one is refused before it is sent.
    const tries = code === "lot_expired" ? 0 : 1;
    const changes = {
      unanswered: new Map(),
      readSerial: async ({ serial: found }: { serial: string }) => ({
        ...serial,
        serial: found,
        expiry:
          code === "lot_expiry_unknown"
            ? undefined
            : code === "lot_expired"
              ? "2026-11-29"
              : "2026-12-01",
      }),
      recordUse: async (input: Sent) => {
        sent.push(input);
        throw { status: 409, detail: { code, fields: ["serial"] } };
      },
    };
    const first = setup(changes);
    await settle();
    await first.scan("data-scan-serial-input", "DZ-1");
    await first.scan("data-scan-lot-input", "planned");
    first.find("data-scan-add-component").click();
    await settle();
    first.find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, tries);
    const refused = async ({ find, scan, page }: typeof first) => {
      await scan("data-scan-serial-input", "dz-1");
      assert.match(page.textContent, /HARD STOP/);
      assert.doesNotMatch(find("data-scan-serial-view").className, /banner-ok/);
      assert.equal(find("data-scan-submit").disabled, true);
      find("data-scan-submit").click();
      await settle();
      assert.equal(sent.length, tries);
    };
    await refused(first);
    // Another time changes nothing, unless the dialyzer was still good then.
    first.type("data-scan-used-at", "2026-11-30T10:00");
    await refused(first);
    first.type("data-scan-used-at", "");
    // Without anything else on the screen, the refusal is still known later.
    first.find("data-scan-remove-component").click();
    first.dispose();
    const second = setup(changes);
    await settle();
    await second.scan("data-scan-lot-input", "planned");
    second.find("data-scan-add-component").click();
    await settle();
    await refused(second);
    // Another one is judged for itself.
    await second.scan("data-scan-serial-input", "DZ-2");
    assert.equal(second.find("data-scan-submit").disabled, false);
  }
});

test("a dialyzer that was too old for one day can fit an earlier one", async () => {
  const { find, scan, type, sent } = setup({
    readSerial: async () => ({ ...serial, expiry: "2026-11-30" }),
    recordUse: async (input: Sent) => {
      sent.push(input);
      throw {
        status: 409,
        detail: { code: "lot_expired", fields: ["serial"] },
      };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  type("data-scan-used-at", "2026-11-29T10:00");
  await scan("data-scan-serial-input", "DZ-1");
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 2);
});

test("a refusal is not undone by the day of another time zone", async () => {
  const { find, scan, type, sent } = setup({
    readSerial: async () => ({ ...serial, expiry: "2026-11-30" }),
    recordUse: async (input: Sent) => {
      sent.push(input);
      throw {
        status: 409,
        detail: { code: "lot_expired", fields: ["serial"] },
      };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  // Somewhere it is the next day already.
  type("data-scan-used-at", "2026-11-30T23:59");
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, true);
  assert.equal(sent.length, 1);
});

test("the copy on this tablet does not undo what the server refused", async () => {
  let copied = true;
  const { find, scan } = setup({
    readSerial: async () => ({ ...serial, copied }),
    recordUse: async () => {
      throw {
        status: 409,
        detail: { code: "serial_unavailable", fields: ["serial"] },
      };
    },
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  find("data-scan-submit").click();
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, true);
  // The server can say that it is free again.
  copied = false;
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, false);
});

test("a refused lot stops the recording as long as it is listed", async () => {
  const { find, scan, page, sent } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [{ ...lot(code, "BL"), lot_code: code, expiry: "2026-11-30" }],
    }),
    recordUse: async (input: Sent) => {
      sent.push(input);
      throw {
        status: 409,
        detail: { code: "lot_expired", fields: ["kit.components.0"] },
      };
    },
  });
  await settle();
  const add = async (code: string) => {
    await scan("data-scan-lot-input", code);
    find("data-scan-add-component").click();
    await settle();
  };
  await scan("data-scan-serial-input", "DZ-1");
  await add("old");
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 1);
  await add("new");
  await scan("data-scan-serial-input", "DZ-1");
  assert.match(page.textContent, /HARD STOP: lot_expired/);
  assert.equal(find("data-scan-submit").disabled, true);
  page.querySelectorAll("[data-scan-remove-component]")[0]!.click();
  assert.equal(find("data-scan-submit").disabled, false);
  // It does not come back by another scan either.
  await add("old");
  assert.equal(find("data-scan-submit").disabled, true);
});

test("a dialyzer without a valid expiry date never looks available", async () => {
  for (const [expiry, owner, words] of [
    ["2026-11-30", "OPERATOR", /expired on 2026-11-30/],
    [null, "OPERATOR", /No expiry date/],
    ["2026-12-31", "OPERATOR", null],
    // Staff read the label of what a patient brings.
    [null, "BYO", null],
  ] as const) {
    const { find, scan } = setup({
      readSerial: async () => ({ ...serial, expiry, owner }),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    const shown = find("data-scan-serial-view");
    if (words) assert.match(shown.textContent, words);
    // The server alone knows the patient and the day at the centre.
    assert.doesNotMatch(shown.className, /banner-ok/);
    if (!words) assert.match(shown.textContent, /server checks/);
    find("data-scan-submit");
  }
});

test("a dialyzer of a patient is not called available for everybody", async () => {
  const { find, scan } = setup({
    readSerial: async () => ({ ...serial, uses: 1, patient_id: "p-1" }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  const shown = find("data-scan-serial-view");
  assert.match(shown.textContent, /belongs to one patient/);
  assert.doesNotMatch(shown.className, /banner-ok/);
});

test("a dialyzer that another window just used is not used again", async () => {
  let taken = false;
  let changed = () => {};
  const { find, scan, page, sent } = setup({
    takenHere: (code: string, session: string) =>
      taken && code === "DZ-1" && session === "session-1",
    watchHere: (act: () => void) => ((changed = act), () => {}),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  await settle();
  taken = true;
  // Before this window hears of it.
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /in use/);
  taken = false;
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, false);
  taken = true;
  changed();
  assert.equal(find("data-scan-submit").disabled, true);
  // The server cannot know yet what waits on this tablet.
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, true);
});

test("a dialyzer that changed since the look is looked up again", async () => {
  let gone = false;
  let changed = () => {};
  const { find, scan, page, sent } = setup({
    changedHere: (code: string) => gone && code === "DZ-1",
    watchHere: (act: () => void) => ((changed = act), () => {}),
  });
  await settle();
  for (const told of [true, false]) {
    gone = false;
    await scan("data-scan-serial-input", "DZ-1");
    if (told) {
      await scan("data-scan-lot-input", "planned");
      find("data-scan-add-component").click();
      await settle();
    }
    gone = true;
    if (told) changed();
    else find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 0);
    assert.equal(page.querySelector("[data-scan-serial-view]"), null);
    assert.match(page.textContent, /Scan it again/);
  }
  // The supplies are still there.
  find("data-scan-remove-component");
});

test("what expired is refused before it is sent, also without a connection", async () => {
  for (const [what, field] of [
    ["serial", "serial"],
    ["lot", "kit.components.0"],
  ] as const) {
    const old = { expiry: "2026-11-30", copied: true };
    const { find, scan, page, sent } = setup({
      // The day at the centre, whatever the zone of this tablet is.
      dayOf: () => "2026-12-01",
      readSerial: async () => ({ ...serial, ...(what === "serial" && old) }),
      findLots: async ({ code }: { code: string }) => ({
        lots: [
          { ...lot("BL", "BL"), lot_code: code, ...(what === "lot" && old) },
        ],
      }),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", "old");
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, 0);
    assert.ok(page.textContent.includes(`HARD STOP: lot_expired (${field})`));
    assert.equal(find("data-scan-submit").disabled, true);
  }
});

test("a receipt alone does not say that a recording counted", async () => {
  let ours = "";
  let answer: () => unknown = () => {
    throw { status: 404, detail: { code: "use_not_recorded" } };
  };
  const other = { ...recorded, serial: "DZ-OTHER", components: [] };
  const run = async (use: () => unknown) => {
    answer = () => {
      throw { status: 404, detail: { code: "use_not_recorded" } };
    };
    const made = setup({
      readUse: async () => answer(),
      readReceipt: async () => ({ event_id: "event-1" }),
      recordUse: async (input: Sent) => {
        ours = input.body.kit.components[0]!.line_id;
        throw new Error("Connection lost");
      },
    });
    await settle();
    await made.scan("data-scan-serial-input", "DZ-1");
    await made.scan("data-scan-lot-input", "planned");
    made.find("data-scan-add-component").click();
    made.find("data-scan-submit").click();
    await settle();
    answer = use;
    made.find("data-scan-check-receipt").click();
    await settle();
    return made;
  };
  // It was looked at and did not count.
  let made = await run(answer);
  assert.match(made.page.textContent, /did not count it/);
  assert.doesNotMatch(made.page.textContent, /already saved|is saved/);
  assert.equal(made.find("data-scan-remove-component").disabled, false);
  // Another one counted.
  made = await run(() => other);
  assert.match(made.page.textContent, /did not count it/);
  assert.match(made.page.textContent, /DZ-OTHER/);
  assert.doesNotMatch(made.page.textContent, /already saved|is saved/);
  // Nobody knows yet, so it stays as it was sent.
  made = await run(() => {
    throw new Error("Connection lost");
  });
  assert.match(made.page.textContent, /not known yet whether it counted/);
  assert.equal(made.find("data-scan-remove-component").disabled, true);
  assert.equal(made.find("data-scan-submit").disabled, false);
  // It is this one.
  made = await run(() => ({
    ...recorded,
    components: [
      {
        line_id: ours,
        lot_id: "lot-planned",
        item_code: "BL",
        lot_code: "L",
        quantity: "1",
      },
    ],
  }));
  assert.match(made.page.textContent, /already saved/);
});

test("a tablet that does not know the day of its centre leaves it to the server", async () => {
  for (const [expiry, tries] of [
    ["2026-11-30", 1],
    ["2026-11-29", 0],
  ] as const) {
    const { find, scan, sent } = setup({
      readSerial: async () => ({ ...serial, expiry }),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, tries, expiry);
  }
});

test("a component that the server would refuse is not added", async () => {
  const { find, scan, type, page } = setup({
    findLots: async ({ code }: { code: string }) => ({
      lots: [{ ...lot("BL", "BL"), labelled: code === "labelled" }],
    }),
  });
  await settle();
  await scan("data-scan-lot-input", "planned");
  for (const wrong of ["0", "0.000", "-1", "1,5", "1.1234567", "one"]) {
    type("data-scan-component-qty", wrong);
    find("data-scan-add-component").click();
    assert.match(page.textContent, /as a number above zero/, wrong);
    assert.equal(page.querySelector("[data-scan-remove-component]"), null);
  }
  type("data-scan-component-qty", "1.5");
  find("data-scan-add-component").click();
  assert.equal(page.querySelectorAll("[data-scan-remove-component]").length, 1);
  await scan("data-scan-lot-input", "labelled");
  find("data-scan-add-component").click();
  assert.match(page.textContent, /Each of these has its own label/);
  assert.equal(page.querySelectorAll("[data-scan-remove-component]").length, 1);
});

test("a time that has not come yet is not sent", async () => {
  const { find, scan, type, page, sent } = setup();
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  type("data-scan-used-at", "2026-12-03T10:00");
  find("data-scan-submit").click();
  await settle();
  assert.equal(sent.length, 0);
  assert.match(page.textContent, /has not come yet/);
});

test("the first day of expiry goes with a recording", async () => {
  const expiries: unknown[] = [];
  for (const owner of ["OPERATOR", "BYO"]) {
    const { find, scan } = setup({
      readSerial: async () => ({ ...serial, owner, expiry: "2027-01-01" }),
      findLots: async () => ({
        lots: [{ ...lot("1", "BL"), expiry: "2027-02-01" }],
      }),
      recordUse: async ({ until }: { until: unknown }) => {
        expiries.push(until);
        throw new Error("Connection lost");
      },
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    if (owner === "BYO")
      for (const name of ["serial-matches", "model-matches", "not-expired"]) {
        const box = find(`data-byo-${name}`);
        box.checked = true;
        box.dispatchEvent({ type: "change" });
      }
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
  }
  // Staff read the label of what a patient brings.
  assert.deepEqual(expiries, ["2027-01-01", "2027-02-01"]);
});

test("a kit has at most as many lines as the server takes", async () => {
  const unanswered = new Map();
  const first = setup({ unanswered });
  await settle();
  await first.scan("data-scan-lot-input", "planned");
  first.find("data-scan-add-component").click();
  first.dispose();
  const [added] = unanswered.get("session-1").components;
  unanswered.get("session-1").components = Array.from(
    { length: 199 },
    (_, n) => ({ ...added, line_id: `line-${n}` }),
  );
  unanswered.get("session-1").leftover = [{ ...added, line_id: "left" }];
  const { find, scan, page } = setup({ unanswered });
  await settle();
  const lines = () =>
    page.querySelectorAll("[data-scan-remove-component]").length;
  const add = async (): Promise<void> => {
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
  };
  await add();
  assert.equal(lines(), 200);
  // Neither a lot from before nor another one goes in any more.
  find("data-scan-leftover-again").click();
  assert.equal(lines(), 200);
  assert.match(page.textContent, /at most 200 lines/);
  find("data-scan-leftover-again");
  await add();
  assert.equal(lines(), 200);
});

test("the day of the centre says whether an earlier time was in time", async () => {
  const { find, scan, type } = setup({
    dayOf: (at: string) =>
      at < "2026-11-30T18:30" ? "2026-11-30" : "2026-12-01",
    readSerial: async () => ({ ...serial, expiry: "2026-11-30" }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  find("data-scan-submit").click();
  await settle();
  assert.equal(find("data-scan-submit").disabled, true);
  const last = new Date("2026-11-30T17:30:00Z");
  const local = new Date(last.getTime() - last.getTimezoneOffset() * 60_000);
  type("data-scan-used-at", local.toISOString().slice(0, 16));
  await scan("data-scan-serial-input", "DZ-1");
  assert.equal(find("data-scan-submit").disabled, false);
});

test("a dialyzer of another patient is refused without the server", async () => {
  for (const [owner, stopped] of [
    ["patient-1", false],
    ["patient-2", true],
    [null, false],
  ] as const) {
    const { find, scan, page, sent } = setup({
      patientOf: () => "patient-1",
      readSerial: async () => ({ ...serial, patient_id: owner }),
    });
    await settle();
    await scan("data-scan-serial-input", "DZ-1");
    await scan("data-scan-lot-input", "planned");
    find("data-scan-add-component").click();
    find("data-scan-submit").click();
    await settle();
    assert.equal(sent.length, stopped ? 0 : 1);
    if (stopped) assert.match(page.textContent, /belongs to another patient/);
  }
});

test("a time outside of the treatment is not sent", async () => {
  const { find, scan, type, page, sent } = setup({
    timesOf: () => ({
      start: "2026-11-29T08:00:00Z",
      end: "2026-11-29T12:00:00Z",
    }),
  });
  await settle();
  await scan("data-scan-serial-input", "DZ-1");
  await scan("data-scan-lot-input", "planned");
  find("data-scan-add-component").click();
  for (const [day, words] of [
    ["28", /before the treatment began/],
    ["30", /after the treatment ended/],
  ] as const) {
    type("data-scan-used-at", `2026-11-${day}T10:00`);
    find("data-scan-submit").click();
    await settle();
    assert.match(page.textContent, words);
  }
  assert.equal(sent.length, 0);
});
