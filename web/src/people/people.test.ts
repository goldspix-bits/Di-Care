import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { PeopleOperations } from "./people.ts";

const { mountPeople, ROLES } = await import("./people.ts");
const AT = "2026-12-24T08:00:00.000Z";
const request = (account: string, requested_by: string) => ({
  request_id: `id-${account}`,
  account,
  person_name: `Name ${account}`,
  role: "capture",
  starts_at: AT,
  expires_at: "2027-03-01T00:00:00Z",
  reason: "new_nurse",
  requested_by,
  requested_at: AT,
});
const grant = (account: string, more: object = {}) => ({
  grant_id: `grant-${account}`,
  person: account,
  account,
  person_name: `Name ${account}`,
  role: "capture",
  state: "active" as const,
  starts_at: AT,
  expires_at: "2027-03-01T00:00:00Z",
  ended_at: null,
  covers_for: null,
  requested_by: "me",
  approved_by: "boss",
  ended_by: null,
  ...more,
});
const people = {
  requests: [request("cato", "boss"), request("dora", "me")],
  grants: [
    grant("me", { role: "admin", requested_by: null, approved_by: null }),
    grant("emil"),
    grant("finn", { state: "ended", ended_at: AT, ended_by: "me" }),
  ],
  more: true,
};

async function setup(changes: Partial<PeopleOperations> = {}) {
  const page = createPage();
  const asked: Parameters<PeopleOperations["requestAccess"]>[0][] = [];
  const above: Parameters<PeopleOperations["requestHeadOffice"]>[0][] = [];
  const decided: Parameters<PeopleOperations["decideAccess"]>[0][] = [];
  const ended: Parameters<PeopleOperations["endAccess"]>[0][] = [];
  const confirmed: string[] = [];
  let keys = 0;
  mountPeople(page.root as unknown as HTMLElement, {
    me: "me",
    now: () => Date.parse(AT),
    createIdempotencyKey: () => `key-${++keys}`,
    confirm: async (action, object_ref) => {
      confirmed.push(`${action} ${object_ref}`);
      return "proof-1";
    },
    readPeople: async () => people,
    requestAccess: async (input) => void asked.push(input),
    requestHeadOffice: async (input) => void above.push(input),
    decideAccess: async (input) => void decided.push(input),
    endAccess: async (input) => void ended.push(input),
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
  const text = () => (page.root as unknown as FakeElement).textContent ?? "";
  return { at, click, fill, text, asked, above, decided, ended, confirmed };
}

test("a request needs every field and keeps what was typed", async () => {
  const page = await setup();
  page.fill("name", " Gita ");
  page.fill("account", "gita-1");
  await page.click("[data-ask]");
  assert.equal(page.asked.length, 0);
  assert.match(page.text(), /Enter the account, the name/);
  assert.equal(page.at("[data-field-name]")!.value, " Gita ");
  page.fill("role", "warehouse", "change");
  page.fill("until", "2026-12-01");
  page.fill("reason", "New in the store");
  await page.click("[data-ask]");
  assert.match(page.text(), /last day is before the start/);
  page.fill("until", "2027-02-28");
  await page.click("[data-ask]");
  const [{ key, body }] = page.asked as [(typeof page.asked)[0]];
  assert.equal(key, "key-1");
  assert.deepEqual(body, {
    requested_at: AT,
    account: "gita-1",
    person_name: "Gita",
    role: "warehouse",
    starts_at: AT,
    expires_at: new Date("2027-02-28T23:59:59").toISOString(),
    reason: "new_in_the_store",
  });
  assert.match(page.text(), /no access until another administrator approves/);
  assert.equal(page.at("[data-field-name]")!.value, "");
});

test("nobody can decide on what they asked for", async () => {
  const page = await setup();
  assert.ok(page.at('[data-approve="cato"]'));
  assert.equal(page.at('[data-approve="dora"]'), null);
  assert.match(page.text(), /Asked by you/);
});

test("an approval carries the second factor for this request only", async () => {
  const page = await setup();
  await page.click('[data-approve="cato"]');
  assert.deepEqual(page.confirmed, []);
  page.fill("decision-reason", "Contract seen");
  await page.click('[data-approve="cato"]');
  assert.deepEqual(page.confirmed, ["access.decide access/id-cato"]);
  assert.deepEqual(page.decided, [
    {
      request_id: "id-cato",
      key: "key-1",
      body: {
        decided_at: AT,
        verdict: "approve",
        reason: "contract_seen",
        proof_id: "proof-1",
      },
    },
  ]);
  assert.match(page.text(), /Name cato can sign in/);
});

test("without the second factor nothing is sent", async () => {
  const page = await setup({
    confirm: async () => {
      throw new Error("closed");
    },
  });
  page.fill("decision-reason", "Contract seen");
  await page.click('[data-reject="cato"]');
  assert.equal(page.decided.length, 0);
  assert.match(page.text(), /Nothing was sent/);
  assert.equal(page.at('[data-reject="cato"]')!.disabled, false);
});

test("access ends after a reason, and never the own one", async () => {
  const page = await setup();
  assert.equal(page.at('[data-choose-end="me"]'), null);
  await page.click('[data-choose-end="emil"]');
  await page.click('[data-end="emil"]');
  assert.equal(page.ended.length, 0);
  page.fill("end-reason", "Left the centre");
  await page.click('[data-end="emil"]');
  assert.deepEqual(page.ended, [
    {
      grant_id: "grant-emil",
      key: "key-1",
      body: { ended_at: AT, reason: "left_the_centre" },
    },
  ]);
  assert.match(page.text(), /access of Name emil has ended/);
});

test("the head office has a request of its own, without a role", async () => {
  const page = await setup();
  page.fill("name", "Hana");
  page.fill("account", "hana-1");
  page.fill("role", "headoffice", "change");
  page.fill("until", "2027-02-28");
  page.fill("reason", "Compares centres");
  await page.click("[data-ask]");
  assert.equal(page.asked.length, 0);
  assert.equal(page.above.length, 1);
  assert.equal(page.above[0]!.body.account, "hana-1");
  assert.equal("role" in page.above[0]!.body, false);
  assert.match(page.text(), /no access until another administrator approves/);
});

test("a renewal starts when the present access ends", async () => {
  const page = await setup();
  await page.click('[data-renew="emil"]');
  assert.equal(page.at("[data-field-account]")!.value, "emil");
  assert.equal(page.at("[data-field-from]"), null);
  page.fill("until", "2027-08-31");
  await page.click("[data-ask]");
  assert.equal(page.asked[0]!.body.starts_at, "2027-03-01T00:00:00Z");
  assert.equal(page.asked[0]!.body.role, "capture");
});

test("a lost answer repeats the identical request", async () => {
  const seen: unknown[] = [];
  const page = await setup({
    endAccess: async (input) => {
      seen.push(input);
      if (seen.length === 1) throw new Error("lost");
    },
  });
  await page.click('[data-choose-end="emil"]');
  page.fill("end-reason", "Left");
  await page.click('[data-end="emil"]');
  await page.click('[data-retry="grants"]');
  assert.equal(seen.length, 2);
  assert.deepEqual(seen[0], seen[1]);
});

test("a refusal says why, and what is over is shown on request", async () => {
  const page = await setup({
    decideAccess: async () => {
      throw { status: 409, detail: { code: "has_role_here" } };
    },
  });
  page.fill("decision-reason", "Contract seen");
  await page.click('[data-approve="cato"]');
  assert.match(page.text(), /another role here in that time/);
  assert.equal(page.at('[data-grant="finn/capture/ended"]'), null);
  await page.click("[data-show-over]");
  assert.ok(page.at('[data-grant="finn/capture/ended"]'));
  assert.match(page.text(), /older access that is not shown/);
  assert.equal(new Set(ROLES.map(([code]) => code)).size, 13);
});

test("a renewal fills the form again, and never while another request is open", async () => {
  let answer: () => void = () => {};
  const page = await setup({
    requestAccess: () => new Promise((resolve) => (answer = () => resolve({}))),
  });
  await page.click('[data-renew="emil"]');
  page.fill("name", "Somebody else");
  await page.click('[data-renew="emil"]');
  assert.equal(page.at("[data-field-name]")!.value, "Name emil");
  page.fill("until", "2027-08-31");
  await page.click("[data-ask]");
  assert.equal(page.at('[data-renew="emil"]')!.disabled, true);
  answer();
  await settle();
  assert.equal(page.at('[data-renew="emil"]')!.disabled, false);
});
