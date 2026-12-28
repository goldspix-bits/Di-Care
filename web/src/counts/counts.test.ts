import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type {
  Adjustment,
  CountsOperations,
  CountView,
  VarianceCase,
} from "./types.ts";

const { mountCounts } = await import("./counts.ts");
const { toAmount, toMinor } = await import("./contract.ts");
const NOW = Date.parse("2026-12-10T08:00:00Z");

function variance(id: string, changes: Partial<VarianceCase> = {}) {
  return {
    case_id: id,
    count_id: `count-${id}`,
    line_id: `line-${id}`,
    item_id: "item",
    item_code: "DZ",
    lot_id: `lot-${id}`,
    lot_code: `LOT-${id}`,
    base_unit: "each",
    delta: "-12.000000",
    exposure_minor: "720000",
    currency: "INR",
    reasons: ["quantity", "value"],
    owner_id: "nurse",
    due_at: "2026-12-12T08:00:00Z",
    state: "open",
    counted_at: "2026-12-05T08:00:00Z",
    opened_at: "2026-12-05T08:00:00Z",
    ...changes,
  } as VarianceCase;
}
function counted(id: string, late = 0): CountView {
  const line = {
    line_id: `line-${id}`,
    item_code: "DZ",
    lot_code: `LOT-${id}`,
    base_unit: "each",
    expected: "140",
    observed: "128",
    delta: "-12",
    exposure_minor: "720000",
    currency: "INR",
    movements: 1,
    late_movements: late,
    case_id: id,
  };
  return {
    count_id: `count-${id}`,
    counted_at: "2026-12-05T08:00:00Z",
    lines: [line, { ...line, lot_code: "LOT-OTHER", case_id: null }],
  } as unknown as CountView;
}
function adjustment(changes: Partial<Adjustment> = {}): Adjustment {
  return {
    adjustment_id: "adj",
    case_id: "A",
    revision: 1,
    lot_id: "lot-A",
    delta: "-12",
    cause: "damaged",
    evidence_ref: "photo/1",
    reverses_id: null,
    state: "open",
    requested_by: "nurse",
    requested_at: "2026-12-06T08:00:00Z",
    decision: null,
    movement_id: null,
    ...changes,
  };
}
const LOT = {
  lot_id: "lot-A",
  lot_code: "LOT-A",
  item_id: "item",
  item_code: "DZ",
  base_unit: "each",
};

type Changes = Partial<Record<keyof CountsOperations, unknown>>;
function setup(changes: Changes = {}, denied: string[] = []) {
  let keys = 0;
  const operations = {
    can: (action: string) => !denied.includes(action),
    me: "checker",
    confirm: async () => "proof-1",
    createIdempotencyKey: () => `key-${++keys}`,
    now: () => NOW,
    findLots: async () => ({ lots: [LOT] }),
    recordCount: async () => ({ count: counted("A") }),
    readCount: async ({ count_id }: { count_id: string }) =>
      counted(count_id.replace("count-", "")),
    readVarianceCases: async () => ({
      open_cases: 2,
      cases: [variance("A"), variance("B")],
      next_cursor: null,
    }),
    listAdjustments: async () => ({ adjustments: [] }),
    listReversible: async () => ({ adjustments: [] }),
    requestAdjustment: async () => ({}),
    requestReversal: async () => ({}),
    decideAdjustment: async () => ({}),
    ...changes,
  } as unknown as CountsOperations;
  const { root, page } = createPage();
  const dispose = mountCounts(root, operations);
  const at = (name: string, value?: string): FakeElement | null =>
    page.querySelector(
      value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`,
    );
  const click = async (name: string, value?: string) => {
    const node = at(name, value);
    assert.ok(node, `${name} ${value ?? ""}`);
    node.click();
    await settle();
  };
  const type = async (name: string, value: string) => {
    const node = at(`field-${name}`);
    assert.ok(node, name);
    node.value = value;
    node.dispatchEvent({ type: "input" });
    node.dispatchEvent({ type: "change" });
    await settle();
  };
  return { page, at, click, type, dispose };
}
function later<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => ((resolve = yes), (reject = no)));
  return { promise, resolve, reject };
}
const waiting = {
  listAdjustments: async () => ({ adjustments: [adjustment()] }),
};

test("a case on two pages is shown once, with every reason", async () => {
  const { page, at } = setup({
    readVarianceCases: async ({ cursor }: { cursor: string | null }) =>
      cursor
        ? {
            open_cases: 2,
            cases: [variance("A"), variance("B")],
            next_cursor: null,
          }
        : { open_cases: 2, cases: [variance("A")], next_cursor: "next" },
  });
  await settle();
  assert.ok(at("case-count", "2/2"));
  assert.equal(page.querySelectorAll('[data-case="A"]').length, 1);
  assert.match(at("case", "A")!.textContent, /large.*value is high/);
});

test("filters say how many of all cases they show", async () => {
  const { at, type } = setup({
    readVarianceCases: async () => ({
      open_cases: 2,
      cases: [
        variance("A"),
        variance("B", { counted_at: "2026-12-08T08:00:00Z" }),
      ],
      next_cursor: null,
    }),
  });
  await settle();
  await type("from", "2026-12-07");
  assert.ok(at("case-count", "1/2"));
  assert.equal(at("case", "A"), null);
  await type("from", "");
  await type("to", "2026-12-05");
  assert.equal(at("case", "B"), null);
  assert.ok(at("case", "A"));
  await type("to", "");
  await type("text", "lot-b");
  assert.ok(at("case", "B"));
  assert.equal(at("case", "A"), null);
});

test("the evidence of one case never shows under another", async () => {
  const slow = later<CountView>();
  const { at, click } = setup({
    readCount: ({ count_id }: { count_id: string }) => {
      if (count_id === "count-A") return slow.promise;
      return Promise.resolve(counted("B"));
    },
  });
  await settle();
  await click("case", "A");
  await click("case", "B");
  slow.resolve(counted("A"));
  await settle();
  assert.ok(at("evidence", "B"));
  assert.ok(at("line", "LOT-B/this"));
  assert.ok(at("line", "LOT-OTHER/other"));
  await click("case", "A");
  assert.ok(at("evidence", "A"));
});

test("a case that cannot be read leaves nothing of the last one", async () => {
  const { at, click } = setup({
    readCount: async ({ count_id }: { count_id: string }) => {
      if (count_id === "count-B")
        throw { status: 404, detail: { code: "not_found" } };
      return counted("A");
    },
  });
  await settle();
  await click("case", "A");
  await click("case", "B");
  assert.equal(at("evidence"), null);
  assert.ok(at("case-problem"));
});

test("the last case disappears while the next one is on its way", async () => {
  const { at, click } = setup({
    readCount: ({ count_id }: { count_id: string }) =>
      count_id === "count-A"
        ? Promise.resolve(counted("A"))
        : new Promise(() => {}),
  });
  await settle();
  await click("case", "A");
  assert.ok(at("evidence", "A"));
  await click("case", "B");
  assert.equal(at("evidence"), null);
});

test("a list that cannot be read leaves no old cases", async () => {
  let fail = false;
  const { at, click } = setup({
    readVarianceCases: async () => {
      if (fail) throw new Error("offline");
      return { open_cases: 1, cases: [variance("A")], next_cursor: null };
    },
  });
  await settle();
  fail = true;
  await click("refresh");
  assert.equal(at("case"), null);
  assert.equal(at("case-count"), null);
  assert.ok(at("list-problem"));
});

test("late movements ask for another count", async () => {
  const { at, click } = setup({ readCount: async () => counted("A", 2) });
  await settle();
  await click("case", "A");
  assert.match(at("late", "2")!.textContent, /Count again/);
});

test("a count is saved once, after a lost answer as well", async () => {
  const sent: { body: { lines: unknown[] } }[] = [];
  const { at, click, type } = setup({
    recordCount: async (input: (typeof sent)[number]) => {
      sent.push(input);
      if (sent.length === 1) throw new Error("lost");
      return { count: counted("A") };
    },
  });
  await settle();
  await type("lot-code", "LOT-A");
  await click("save-count");
  assert.ok(at("refused", "count"));
  await type("observed", "128");
  await type("cost", "600.5");
  await type("cause", "Box damaged");
  await click("save-count");
  assert.ok(at("unanswered", "count"));
  assert.equal(at("saved"), null);
  await click("retry", "count");
  assert.deepEqual(sent[1], sent[0]);
  assert.deepEqual(sent[0]!.body.lines, [
    {
      item_id: "item",
      lot_id: "lot-A",
      observed: "128",
      unit_cost: { minor: 60050, currency: "INR" },
      reported_cause: "box_damaged",
    },
  ]);
  assert.ok(at("saved", "count"));
  // The new case opens by itself.
  assert.ok(at("evidence", "A"));
});

test("a person chooses between two lots with one code", async () => {
  let sent = 0;
  const { at, click, type } = setup({
    findLots: async () => ({ lots: [LOT, { ...LOT, lot_id: "lot-2" }] }),
    recordCount: async () => (sent += 1),
  });
  await settle();
  await type("lot-code", "LOT-A");
  await type("observed", "5");
  await click("save-count");
  assert.match(at("refused", "count")!.textContent, /choose the lot/);
  assert.equal(sent, 0);
});

test("asking changes nothing until somebody else decides", async () => {
  const sent: Record<string, unknown>[] = [];
  const { at, click, type } = setup({
    requestAdjustment: async (input: Record<string, unknown>) =>
      sent.push(input),
  });
  await settle();
  await click("case", "A");
  await click("ask", "correction");
  assert.ok(at("refused", "case"));
  await type("request-cause", "Damaged");
  await type("request-evidence", "photo/1");
  await click("ask", "correction");
  assert.deepEqual(sent, [
    {
      case_id: "A",
      key: "key-1",
      body: {
        requested_at: "2026-12-10T08:00:00.000Z",
        cause: "damaged",
        evidence_ref: "photo/1",
      },
    },
  ]);
  assert.match(at("saved", "case")!.textContent, /Nothing changes until/);
});

test("nobody decides on their own request", async () => {
  const { at, click } = setup({ ...waiting, me: "nurse" });
  await settle();
  await click("case", "A");
  assert.ok(at("own-request"));
  assert.equal(at("decide"), null);
});

test("a decision needs the second factor for exactly this request", async () => {
  const asked: string[][] = [];
  const sent: { body: Record<string, unknown> }[] = [];
  const answer = later<string>();
  const { at, click, type } = setup({
    ...waiting,
    confirm: (...given: string[]) => {
      asked.push(given);
      return answer.promise;
    },
    decideAdjustment: async (input: (typeof sent)[number]) => {
      sent.push(input);
      if (sent.length === 1) throw new Error("lost");
    },
  });
  await settle();
  await click("case", "A");
  await click("decide", "approve");
  assert.equal(asked.length, 0);
  await type("decision-reason", "Photo checked");
  await click("decide", "approve");
  assert.deepEqual(asked, [["stock.adjustment.decide", "adjustment/adj"]]);
  assert.equal(sent.length, 0);
  assert.equal(at("decide", "approve")!.disabled, true);
  // The case stays until it is settled.
  assert.equal(at("case", "B")!.disabled, true);
  answer.resolve("proof-1");
  await settle();
  assert.equal(at("saved"), null);
  await click("retry", "case");
  assert.deepEqual(sent[1], sent[0]);
  assert.deepEqual(sent[0]!.body, {
    decided_at: "2026-12-10T08:00:00.000Z",
    verdict: "approve",
    reason: "photo_checked",
    proof_id: "proof-1",
  });
  assert.equal(asked.length, 1);
  assert.match(at("saved", "case")!.textContent, /stock is corrected/);
});

test("without the second factor nothing is sent", async () => {
  let sent = 0;
  const { at, click, type } = setup({
    ...waiting,
    confirm: async () => {
      throw new Error("closed");
    },
    decideAdjustment: async () => (sent += 1),
  });
  await settle();
  await click("case", "A");
  await type("decision-reason", "checked");
  await click("decide", "reject");
  assert.equal(sent, 0);
  assert.match(at("refused", "case")!.textContent, /Nothing was sent/);
  assert.equal(at("decide", "reject")!.disabled, false);
});

test("a reversal waits although its case is closed", async () => {
  const back = adjustment({ adjustment_id: "back", reverses_id: "adj" });
  const { at, click } = setup({
    readVarianceCases: async () => ({
      open_cases: 0,
      cases: [],
      next_cursor: null,
    }),
    listAdjustments: async ({ case_id }: { case_id: string | null }) => ({
      adjustments: case_id
        ? [adjustment({ state: "posted" }), { ...back, revision: 2 }]
        : [back],
    }),
  });
  await settle();
  assert.ok(at("case-count", "0/0"));
  await click("case", "A");
  assert.ok(at("adjustment", "1/posted"));
  assert.ok(at("decide", "approve"));
  assert.equal(at("ask"), null);
});

test("a posted correction can be reversed once", async () => {
  const history = [adjustment({ state: "posted" })];
  const sent: { adjustment_id: string }[] = [];
  let open = true;
  const { at, click, type } = setup({
    readVarianceCases: async () => ({
      open_cases: open ? 1 : 0,
      cases: open ? [variance("A")] : [],
      next_cursor: null,
    }),
    listAdjustments: async ({ case_id }: { case_id: string | null }) => ({
      adjustments: case_id ? history : [],
    }),
    requestReversal: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  await click("case", "A");
  open = false;
  await click("refresh");
  await type("request-cause", "Wrong lot");
  await type("request-evidence", "note/2");
  await click("ask", "reversal");
  assert.equal(sent[0]!.adjustment_id, "adj");
  history.push(
    adjustment({ adjustment_id: "b", reverses_id: "adj", state: "posted" }),
  );
  await click("refresh");
  assert.equal(at("ask"), null);
});

test("each part appears only with its right", async () => {
  for (const changes of [waiting, {}]) {
    const { at, click } = setup(changes, [
      "stock.count",
      "stock.adjustment.request",
      "stock.adjustment.decide",
    ]);
    await settle();
    await click("case", "A");
    assert.ok(at("evidence", "A"));
    for (const name of ["find-lot", "ask", "decide"])
      assert.equal(at(name), null, name);
  }
});

test("a closed view ignores the second factor that comes later", async () => {
  const answer = later<string>();
  let sent = 0;
  const { page, click, type, dispose } = setup({
    ...waiting,
    confirm: () => answer.promise,
    decideAdjustment: async () => (sent += 1),
  });
  await settle();
  await click("case", "A");
  await type("decision-reason", "checked");
  await click("decide", "approve");
  dispose();
  answer.resolve("proof-1");
  await settle();
  assert.equal(sent, 0);
  assert.equal(page.textContent, "");
});

test("amounts are exact, and an unknown one is not zero", () => {
  assert.deepEqual(
    ["600", "600.5", "600.55", "0.07", "1e3", "1,000", "-1", "1.005"].map(
      toMinor,
    ),
    [60000, 60050, 60055, 7, null, null, null, null],
  );
  assert.equal(toAmount("720000", "INR"), "7200.00 INR");
  assert.equal(toAmount("5", "INR"), "0.05 INR");
  assert.equal(toAmount("123.500000", "INR"), "1.23+ INR");
  assert.equal(toAmount(null, "INR"), "unknown value");
});

test("the cost and the cause of one lot never go on to the next", async () => {
  const sent: { body: { lines: Record<string, unknown>[] } }[] = [];
  const { at, click, type } = setup({
    recordCount: async (input: (typeof sent)[number]) => {
      sent.push(input);
      return { count: counted("A") };
    },
  });
  await settle();
  await type("lot-code", "LOT-A");
  await type("observed", "128");
  await type("cost", "10");
  await click("save-count");
  await type("lot-code", "LOT-A");
  assert.equal(at("field-cost")!.value, "");
  await type("observed", "5");
  await click("save-count");
  assert.equal(sent[1]!.body.lines[0]!.unit_cost, null);
});

test("the figures of one lot never move to another of the same code", async () => {
  const { at, type } = setup({
    findLots: async () => ({
      lots: [
        LOT,
        { ...LOT, lot_id: "lot-B", item_id: "other", item_code: "BAG" },
      ],
    }),
  });
  await settle();
  await type("lot-code", "LOT-A");
  await type("lot", "lot-A");
  for (const [name, value] of [
    ["observed", "128"],
    ["cost", "10"],
    ["cause", "damaged"],
  ] as const)
    await type(name, value);
  await type("lot", "lot-B");
  for (const name of ["observed", "cost", "cause"])
    assert.equal(at(`field-${name}`)!.value, "", name);
});

test("without its code, no lot is counted", async () => {
  let saved = 0;
  const slow = later<unknown>();
  let first = true;
  const { at, type } = setup({
    findLots: () => {
      if (first) return Promise.resolve({ lots: [LOT] });
      return slow.promise;
    },
    recordCount: async () => (saved += 1),
  });
  await settle();
  await type("lot-code", "LOT-A");
  assert.ok(at("save-count"));
  await type("lot-code", "");
  assert.equal(at("save-count"), null);
  // Neither does an answer to the question before.
  first = false;
  await type("lot-code", "LOT-A");
  await type("lot-code", "");
  slow.resolve({ lots: [LOT] });
  await settle();
  assert.equal(at("save-count"), null);
  assert.equal(saved, 0);
});

test("a cause that cannot be kept is not left out in silence", async () => {
  let saved = 0;
  const { at, click, type } = setup({
    recordCount: async () => (saved += 1),
  });
  await settle();
  await type("lot-code", "LOT-A");
  await type("observed", "5");
  await type("cause", "टूटा");
  await click("save-count");
  assert.match(at("refused", "count")!.textContent, /cause/);
  assert.equal(saved, 0);
});

test("the evidence written for one case never appears under a new one", async () => {
  const { at, click, type } = setup({
    recordCount: async () => ({ count: counted("B") }),
  });
  await settle();
  await click("case", "A");
  await type("request-cause", "Broken");
  await type("request-evidence", "photo/A");
  await type("lot-code", "LOT-A");
  await type("observed", "128");
  await click("save-count");
  // The new case is one press away, and has nothing of the last one.
  assert.ok(at("evidence", "A"));
  assert.equal(at("field-request-evidence")!.value, "photo/A");
  await click("open-new-case");
  assert.ok(at("evidence", "B"));
  assert.equal(at("field-request-evidence")!.value, "");
});

test("a request without an answer keeps its own case open", async () => {
  const { at, click, type } = setup({
    recordCount: async () => ({ count: counted("B") }),
    requestAdjustment: () => Promise.reject(new Error("lost")),
  });
  await settle();
  await click("case", "A");
  await type("request-cause", "Broken");
  await type("request-evidence", "photo/A");
  await click("ask", "correction");
  await type("lot-code", "LOT-A");
  await type("observed", "128");
  await click("save-count");
  assert.ok(at("evidence", "A"));
  assert.ok(at("retry", "case"));
  assert.equal(at("open-new-case")!.disabled, true);
});

const NAMES = {
  count_id: "count-A",
  item_code: "DZ",
  lot_code: "LOT-A",
  base_unit: "each",
};
const NONE = async () => ({ open_cases: 0, cases: [], next_cursor: null });

test("a reversal says which lot it changes and what was counted", async () => {
  const back = adjustment({ ...NAMES, adjustment_id: "b", reverses_id: "adj" });
  const read: string[] = [];
  const { at, click } = setup({
    readVarianceCases: NONE,
    listAdjustments: async () => ({ adjustments: [back] }),
    readCount: async ({ count_id }: { count_id: string }) => {
      read.push(count_id);
      return counted("A");
    },
  });
  await settle();
  assert.match(at("case", "A")!.textContent, /DZ, lot LOT-A.*-12 each/);
  await click("case", "A");
  assert.deepEqual(read, ["count-A"]);
  assert.match(at("evidence")!.textContent, /Records say 140, counted 128/);
  assert.ok(at("decide", "approve"));
});

test("a corrected case is still there for whoever comes back later", async () => {
  const posted = adjustment({ ...NAMES, state: "posted" });
  const sent: { adjustment_id: string }[] = [];
  const { at, click, type } = setup({
    readVarianceCases: NONE,
    listAdjustments: async ({ case_id }: { case_id: string | null }) => ({
      adjustments: case_id ? [posted] : [],
    }),
    listReversible: async () => ({ adjustments: [posted] }),
    requestReversal: async (input: (typeof sent)[number]) => sent.push(input),
  });
  await settle();
  assert.match(at("case", "A")!.textContent, /Corrected.*LOT-A/);
  await click("case", "A");
  await type("request-cause", "Wrong lot");
  await type("request-evidence", "note/2");
  await click("ask", "reversal");
  assert.equal(sent[0]!.adjustment_id, "adj");
});

test("a returned reversal can be asked for again", async () => {
  const { at, click } = setup({
    readVarianceCases: NONE,
    listReversible: async () => ({
      adjustments: [adjustment({ ...NAMES, state: "posted" })],
    }),
    listAdjustments: async ({ case_id }: { case_id: string | null }) => ({
      adjustments: case_id
        ? [
            adjustment({ state: "posted" }),
            adjustment({
              adjustment_id: "b",
              reverses_id: "adj",
              state: "returned",
            }),
          ]
        : [],
    }),
  });
  await settle();
  await click("case", "A");
  assert.ok(at("ask", "reversal"));
});

test("a case that closes between two pages is not shown as open", async () => {
  let closed = false;
  const { at } = setup({
    readVarianceCases: async ({ cursor }: { cursor: string | null }) => {
      if (closed && !cursor)
        return { open_cases: 1, cases: [variance("B")], next_cursor: null };
      if (!cursor)
        return { open_cases: 2, cases: [variance("A")], next_cursor: "next" };
      closed = true;
      return { open_cases: 1, cases: [variance("B")], next_cursor: null };
    },
  });
  await settle();
  assert.ok(at("case-count", "1/1"));
  assert.equal(at("case", "A"), null);
});
