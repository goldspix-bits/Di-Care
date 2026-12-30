import assert from "node:assert/strict";
import test from "node:test";
import type { AuditPage } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { AuditQuery } from "./audit.ts";

const { mountAudit, named } = await import("./audit.ts");
const AT = "2026-12-24T08:00:00Z";
const PERSON = "6eab261a-6fc6-4779-bd00-000000000001";
const page = (changes: Partial<AuditPage> = {}): AuditPage => ({
  since: "2026-12-17T08:00:00Z",
  until: AT,
  next: null,
  rows: [
    {
      recorded_at: AT,
      kind: "read",
      person: PERSON,
      operation: "readSession",
      object_ref: "session-1",
      decision: "denied",
    },
  ],
  ...changes,
});

async function setup(
  answer: (asked: AuditQuery, n: number) => Promise<AuditPage>,
) {
  const dom = createPage();
  const asked: AuditQuery[] = [];
  mountAudit(dom.root as unknown as HTMLElement, {
    search: (query) => answer(query, asked.push(query)),
  });
  await settle();
  const at = (selector: string) =>
    (dom.root as unknown as FakeElement).querySelector(
      selector,
    ) as FakeElement | null;
  const click = async (selector: string) => {
    at(selector)!.click();
    await settle();
  };
  const fill = (name: string, value: string) => {
    const node = at(`[data-field-${name}]`)!;
    node.value = value;
    node.dispatchEvent(new Event("input"));
  };
  return { at, click, fill, asked, text: () => dom.root.textContent ?? "" };
}

test("the last days are shown at once, with refusals marked", async () => {
  const view = await setup(async () => page());
  assert.deepEqual(view.asked, [{}]);
  assert.ok(view.at('[data-row="readSession/denied"]'));
  assert.match(view.text(), /Read session, refused/);
  assert.match(view.text(), /Record session-1/);
  assert.equal(view.at("[data-older]"), null);
});

test("every filter is sent", async () => {
  const view = await setup(async () => page());
  view.fill("since", "2026-12-01T00:00");
  view.fill("person", ` ${PERSON} `);
  view.fill("patient", PERSON);
  view.fill("record", " D-1 ");
  await view.click("[data-refused-only]");
  await view.click('[data-search="true"]');
  assert.deepEqual(view.asked[1], {
    since: new Date("2026-12-01T00:00").toISOString(),
    person: PERSON,
    patient: PERSON,
    object_ref: "D-1",
    refused_only: true,
  });
});

test("older rows are added within the same period", async () => {
  const view = await setup(async (_, n) =>
    n === 1 ? page({ next: "mark" }) : page(),
  );
  assert.match(view.text(), /1 or more/);
  await view.click("[data-older]");
  assert.deepEqual(view.asked[1], {
    since: page().since,
    until: AT,
    before: "mark",
  });
  assert.match(view.text(), /2 from/);
  assert.equal(view.at("[data-older]"), null);
});

test("a failed search shows no old rows", async () => {
  const view = await setup(async (_, n) => {
    if (n === 1) return page();
    if (n === 2) throw new Error("lost");
    throw { status: 422, detail: { code: "invalid_period" } };
  });
  await view.click('[data-search="true"]');
  assert.match(view.text(), /Nothing is known/);
  assert.equal(view.at('[data-row="readSession/denied"]'), null);
  await view.click('[data-search="true"]');
  assert.match(view.text(), /at most 92 days/);
});

test("half an identifier is not sent", async () => {
  const view = await setup(async () => page());
  view.fill("person", "avery");
  await view.click('[data-search="true"]');
  assert.equal(view.asked.length, 1);
  assert.match(view.text(), /full identifier/);
  assert.equal(view.at('[data-row="readSession/denied"]'), null);
});

test("operations are named in words", () => {
  assert.equal(named("readDigestPdf"), "Read digest pdf");
  assert.equal(named("stock.goods_received"), "Stock goods received");
  assert.equal(named("unknown"), "Something that was refused");
});

test("half a time is named beside its field, and stops one search", async () => {
  const view = await setup(async () => page());
  Object.assign(view.at("[data-field-since]")!, {
    validity: { badInput: true },
  });
  await view.click('[data-search="true"]');
  assert.equal(view.asked.length, 1);
  assert.match(view.text(), /not clear/);
  assert.match(view.text(), /This time is not complete/);
  await view.click('[data-search="true"]');
  assert.equal(view.asked.length, 2);
});
