import assert from "node:assert/strict";
import test from "node:test";
import type { MonthList, MonthRequest } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { mountMonthly, totalsOf } = await import("./monthly.ts");

const list = (revision: number, patients: number): MonthList => ({
  definitions: "awaiting_approval",
  months: ["2026-11-01", "2026-10-01"],
  records: revision
    ? [
        {
          month: "2026-11-01",
          revision,
          recorded_at: "2026-12-02T08:00:00Z",
          recorded_by: "somebody",
          totals: { patients },
        },
      ]
    : [],
});

async function setup(record: (body: MonthRequest) => Promise<unknown>) {
  const dom = createPage();
  const held = { answer: list(0, 0) };
  const sent: { month: string; key: string; body: MonthRequest }[] = [];
  let keys = 0;
  const unmount = mountMonthly(dom.root as unknown as HTMLElement, {
    read: async () => held.answer,
    record: async (input) => {
      sent.push(input);
      return (await record(input.body)) as never;
    },
    createIdempotencyKey: () => `key-${++keys}`,
  });
  await settle();
  const root = dom.root as unknown as FakeElement;
  const find = (selector: string) => root.querySelectorAll(selector)[0]!;
  return {
    held,
    sent,
    unmount,
    text: () => root.textContent ?? "",
    value: (field: string) => find(`[data-field-${field}]`).value,
    type: (field: string, value: string) => {
      const node = find(`[data-field-${field}]`);
      node.value = value;
      node.dispatchEvent(new Event("input"));
      node.dispatchEvent(new Event("change"));
    },
    retry: async () => {
      find("[data-retry]").click();
      await settle();
    },
    save: async () => {
      find("[data-save]").click();
      await settle();
    },
  };
}

test("typed text becomes totals, or a sentence that says what is wrong", () => {
  const of = (...typed: [never, string][]) => totalsOf(new Map(typed));
  const f = (name: string, text: string) =>
    [name as never, text] as [never, string];
  assert.deepEqual(of(f("deaths", " 0 ")), { deaths: 0 });
  assert.match(of() as string, /at least one number/);
  assert.match(of(f("deaths", "1.5")) as string, /“Deaths” needs a whole/);
  assert.match(of(f("staff", "4")) as string, /both “Clinical staff”/);
  assert.match(
    of(f("staff", "4"), f("staff_trained", "5")) as string,
    /can't be more than “Clinical staff”/,
  );
  assert.deepEqual(of(f("patients", "4")), { patients: 4 });
  assert.match(of(f("catheter_patients", "4")) as string, /Fill in both/);
});

test("the newest month is saved with the revision that was seen", async () => {
  const page = await setup(async () => {
    page.held.answer = list(1, 24);
  });
  assert.match(page.text(), /clinician still has to approve/);
  await page.save();
  assert.match(page.text(), /at least one number/);
  assert.equal(page.sent.length, 0);
  page.type("patients", "24");
  await page.save();
  assert.equal(page.sent[0]!.month, "2026-11-01");
  assert.equal(page.sent[0]!.body.previous_revision, 0);
  assert.deepEqual(page.sent[0]!.body.totals, { patients: 24 });
  assert.match(page.text(), /Saved for/);
  page.type("patients", "25");
  await page.save();
  assert.equal(page.sent[1]!.body.previous_revision, 1);
  page.unmount();
});

test("a lost answer is sent again as the same request", async () => {
  let fails = true;
  const page = await setup(async () => {
    if (fails) throw new TypeError("offline");
    page.held.answer = list(1, 24);
  });
  page.type("patients", "24");
  await page.save();
  assert.match(page.text(), /Nobody knows yet whether this was saved/);
  fails = false;
  await page.retry();
  assert.deepEqual(page.sent[1], page.sent[0]);
  assert.match(page.text(), /Saved for/);
  page.unmount();
});

test("numbers that somebody else saved are shown beside the typed ones", async () => {
  const page = await setup(async () => {
    page.held.answer = list(1, 30);
    throw { status: 409, detail: { code: "stale_revision" } };
  });
  page.type("patients", "24");
  await page.save();
  assert.match(page.text(), /Somebody else saved this month/);
  assert.match(page.text(), /Patients on regular dialysis \(saved: 30\)/);
  assert.equal(page.value("patients"), "24");
  await page.save();
  assert.equal(page.sent[1]!.body.previous_revision, 1);
  page.unmount();
});
