import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { ReuseOperations } from "./reuse.ts";

const { mountReuse } = await import("./reuse.ts");
const { sayCheck } = await import("./problems.ts");
const AT = "2026-12-24T08:00:00.000Z";
const unit = {
  serial_id: "unit-1",
  serial: "DZ-1",
  owner: "OPERATOR" as const,
  state: "AVAILABLE" as const,
  version: 2,
  uses: 1,
  max_uses: 3,
  in_use: false,
  patient_id: "patient-1",
  item_code: "DZ",
  lot_code: "L1",
  expiry: "2099-01-01",
};
const policy = (id: string, state: string, requested_by = "boss") => ({
  policy_id: id,
  item_id: "item-1",
  item_code: "DZ",
  max_uses: 3,
  min_volume_pct: 80,
  evidence_ref: "IFU-7",
  reason: "maker_permits",
  state,
  requested_by,
  requested_at: AT,
  decided_by: null,
  decided_at: null,
});
const receipt = { event_id: "event-1", accepted_at: AT };

async function setup(
  actions: string[],
  changes: Record<string, unknown> = {},
  policies = [policy("one", "open"), policy("two", "in_force")],
) {
  const { page, root } = createPage();
  const sent: [string, unknown][] = [];
  let keys = 0;
  const note = (name: string, answer: unknown) => async (input: unknown) => {
    sent.push([name, input]);
    return answer;
  };
  mountReuse(root, {
    me: "me",
    can: (action: string) => actions.includes(action),
    now: () => Date.parse(AT),
    createIdempotencyKey: () => `key-${++keys}`,
    confirm: async (action: string, object: string) => {
      sent.push(["confirm", `${action} ${object}`]);
      return "proof-1";
    },
    readPolicies: async () => ({
      policies,
      items: [{ item_id: "item-1", code: "DZ" }],
    }),
    readDisputes: async () => ({ disputes: [] }),
    request: note("request", {}),
    decide: note("decide", {}),
    end: note("end", {}),
    test: note("test", { receipt, serial: unit }),
    discard: note("discard", { receipt, serial: unit }),
    ...changes,
  } as unknown as ReuseOperations);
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
  return { at, click, fill, sent, text: () => page.textContent ?? "" };
}

const fillTest = (page: Awaited<ReturnType<typeof setup>>, leak = "yes") => {
  page.fill("test-serial", " DZ-1 ");
  page.fill("test-volume", "92");
  page.fill("test-leak", leak);
  page.fill("test-clear", "yes");
  page.fill("test-label", "yes");
  page.fill("test-evidence", "FORM-12");
};

test("a test needs every answer and tells what follows from it", async () => {
  const page = await setup(["reuse.test"]);
  await page.click("[data-test]");
  assert.equal(page.sent.length, 0);
  fillTest(page);
  await page.click("[data-test]");
  assert.deepEqual(page.sent, [
    [
      "test",
      {
        serial: "DZ-1",
        key: "key-1",
        body: {
          tested_at: AT,
          volume_pct: 92,
          leak_passed: true,
          disinfectant_clear: true,
          label_readable: true,
          evidence_ref: "FORM-12",
        },
      },
    ],
  ]);
  assert.match(page.text(), /passed. It is ready for use 2 of 3/);
});

test("a failed test says that the dialyzer is gone", async () => {
  const page = await setup(["reuse.test"], {
    test: async () => ({ receipt, serial: { ...unit, state: "DISCARDED" } }),
  });
  fillTest(page, "no");
  await page.click("[data-test]");
  assert.match(page.text(), /failed and is discarded/);
});

test("a discard keeps what was entered when it is refused", async () => {
  const page = await setup(["stock.discard"], {
    discard: async () => {
      throw { status: 409, detail: { code: "already_discarded" } };
    },
  });
  page.fill("discard-serial", "DZ-1");
  await page.click("[data-discard]");
  assert.match(page.text(), /Scan the dialyzer and enter the reason/);
  page.fill("discard-reason", "Blood leak");
  await page.click("[data-discard]");
  assert.match(page.text(), /was discarded before/);
  assert.equal(page.at("[data-field-discard-reason]")!.value, "Blood leak");
});

test("a decision needs a reason and the second factor", async () => {
  const page = await setup(["reuse.decide"]);
  await page.click('[data-approve="one"]');
  assert.equal(page.sent.length, 0);
  page.fill("decision-reason", "Permission seen");
  await page.click('[data-approve="one"]');
  assert.deepEqual(page.sent, [
    ["confirm", "reuse.decide reuse/one"],
    [
      "decide",
      {
        policy_id: "one",
        key: "key-1",
        body: {
          decided_at: AT,
          verdict: "approve",
          reason: "permission_seen",
          proof_id: "proof-1",
        },
      },
    ],
  ]);
});

test("reuse ends at once, without a second factor", async () => {
  const page = await setup(["reuse.decide"]);
  page.fill("decision-reason", "Recall");
  await page.click('[data-end="two"]');
  assert.deepEqual(
    page.sent.map(([name]) => name),
    ["end"],
  );
});

test("nobody decides on their own request, and others see no buttons", async () => {
  const mine = [policy("one", "open", "me")];
  const own = await setup(["reuse.decide"], {}, mine);
  assert.equal(own.at("[data-approve]"), null);
  assert.match(own.text(), /Somebody else has to decide/);
  const reader = await setup(["reuse.read"]);
  for (const name of ["approve", "end", "test", "discard", "ask"])
    assert.equal(reader.at(`[data-${name}]`), null, name);
});

test("a request names the item, or the patients' own dialyzers", async () => {
  const page = await setup(["reuse.request"], {}, []);
  assert.match(page.text(), /Every dialyzer is used once/);
  page.fill("policy-item", "own");
  page.fill("policy-uses", "1");
  page.fill("policy-evidence", "IFU-7");
  page.fill("policy-reason", "Maker permits");
  await page.click("[data-ask]");
  assert.equal(page.sent.length, 0);
  page.fill("policy-uses", "4");
  await page.click("[data-ask]");
  const [[, sent]] = page.sent as [string, { body: object }][];
  assert.deepEqual(sent.body, {
    requested_at: AT,
    item_id: null,
    max_uses: 4,
    min_volume_pct: 80,
    evidence_ref: "IFU-7",
    reason: "maker_permits",
  });
});

test("the check before the start says what to do", () => {
  const say = (problem: string | null, more: object = {}) =>
    sayCheck({ serial: { ...unit, ...more }, problem, day: "2026-12-24" });
  assert.match(say(null), /fits this patient \(use 2 of 3\)/);
  assert.match(say(null, { uses: 0, owner: "BYO" }), /new.*Compare its serial/);
  assert.match(say("release_missing"), /Do not use DZ-1.*no passed test/);
  assert.match(say("something_new"), /Reason: something_new/);
});

test("reports that compete are shown, and the unit can be discarded", async () => {
  const claim = {
    claim_id: "c1",
    session_id: "s1",
    patient_id: "patient-1",
    decision: "accepted",
    reason: null,
    occurred_at: AT,
    received_at: AT,
    recorded_by: "me",
  };
  const dispute = {
    dispute_id: "d1",
    serial_id: "unit-1",
    serial: "DZ-1",
    expected_version: 2,
    opened_at: AT,
    discarded: false,
    claims: [
      claim,
      { ...claim, decision: "contested", reason: "serial_changed" },
    ],
  };
  const gone = { ...dispute, serial: "DZ-2", discarded: true };
  const page = await setup(["stock.read", "stock.discard"], {
    readDisputes: async () => ({ disputes: [dispute, gone] }),
  });
  assert.match(page.text(), /DZ-1 is on hold/);
  assert.match(page.text(), /somebody else used the dialyzer meanwhile/);
  assert.equal(page.at('[data-pick="DZ-2"]'), null);
  await page.click('[data-pick="DZ-1"]');
  await page.click("[data-discard]");
  assert.deepEqual(page.sent, [
    [
      "discard",
      {
        serial: "DZ-1",
        key: "key-1",
        body: { discarded_at: AT, reason: "reports_do_not_fit_together" },
      },
    ],
  ]);
});

test("disputes stay hidden from people who may not read stock", async () => {
  const page = await setup(["reuse.test"], {
    readDisputes: async () => assert.fail("not asked"),
  });
  assert.doesNotMatch(page.text(), /do not fit together/);
});
