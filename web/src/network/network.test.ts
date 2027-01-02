import assert from "node:assert/strict";
import test from "node:test";
import type { Figures, Network } from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { mountNetwork } = await import("./network.ts");
const { freshness, inShort, measures, toDo } = await import("./figures.ts");
const none: Figures = {
  centres: 0,
  booked: 0,
  delivered: 0,
  missed: 0,
  cancelled: 0,
  scanned: 0,
  unrecorded: 0,
  station_days: 0,
  fault_hours: "0.0",
  billing_matched: 0,
  billing_differs: 0,
  billing_late: 0,
  billing_unknown: 0,
  money: [],
  used: [],
};
const week = (delivered: number, scanned: number): Figures => ({
  ...none,
  centres: 1,
  booked: delivered + 1,
  delivered,
  missed: 1,
  scanned,
  station_days: 10,
  money: [
    {
      currency: "INR",
      expected_minor: 500000,
      invoiced_minor: 400000,
      late_minor: 90000,
      under_minor: 10000,
      over_minor: 0,
      expenses_minor: 0,
    },
  ],
  used: [{ kind: "power", unit: "kWh", amount: "90.0" }],
});
const AT = "2026-12-24T08:00:00Z";
const network = (): Network => {
  const good = [week(20, 20), week(20, 20), none];
  const bad = [week(20, 19), week(20, 10), none];
  const total = good.map((one, n) => ({
    ...one,
    centres: one.centres * 2,
    delivered: one.delivered + bad[n]!.delivered,
    booked: one.booked + bad[n]!.booked,
    scanned: one.scanned + bad[n]!.scanned,
  }));
  return {
    as_of: AT,
    scan_target: 95,
    weeks: [
      { start: "2026-12-07", end: "2026-12-13", complete: true },
      { start: "2026-12-14", end: "2026-12-20", complete: true },
      { start: "2026-12-21", end: "2026-12-27", complete: false },
    ],
    months: [{ start: "2026-12-01", end: "2026-12-31", complete: false }],
    total: { weeks: total, months: [total[0]!] },
    centres: [["Aspen", "a", good] as const, ["Birch", "b", bad] as const].map(
      ([name, site_id, weeks]) => ({
        site_id,
        entity_id: null,
        name,
        trend: { weeks: [...weeks], months: [weeks[0]!] },
        last_recorded_at: AT,
      }),
    ),
    actions: [
      {
        kind: "loop_held",
        priority: "safety",
        site_id: "b",
        entity_id: null,
        count: 1,
        due_at: AT,
        amounts: [],
        percent: null,
        percent_before: null,
        owners: ["Water Person"],
        owner_by: "role",
      },
      {
        kind: "invoice_late",
        priority: "money",
        site_id: "a",
        entity_id: null,
        count: 2,
        due_at: null,
        amounts: [{ currency: "INR", amount_minor: 90000 }],
        percent: null,
        percent_before: null,
        owners: [],
        owner_by: "role",
      },
    ],
  };
};

async function setup(read: () => Promise<Network>) {
  const dom = createPage();
  const unmount = mountNetwork(dom.root as unknown as HTMLElement, { read });
  await settle();
  const root = dom.root as unknown as FakeElement;
  const all = (selector: string) =>
    root.querySelectorAll(selector) as FakeElement[];
  const choose = async (field: string, value: string) => {
    const node = all(`[data-field-${field}]`)[0]!;
    node.value = value;
    node.dispatchEvent(new Event("change"));
    await settle();
  };
  const row = (code: string) =>
    all(`[data-measure="${code}"]`)[0]!.children.map((one) => one.textContent);
  return { all, choose, row, unmount, text: () => root.textContent ?? "" };
}

test("the last full week is told in sentences from its figures", () => {
  const lines = inShort(network());
  assert.match(lines[0]!, /^40 of 42 booked sessions were delivered at 2 cen/);
  assert.match(lines[1]!, /75% .*, 22\.5 points less than the week before/);
  assert.match(lines[2]!, /fell most at Birch, by 45 points/);
  assert.match(lines[3]!, /900.* not invoiced in time and .*100/);
  const empty = network();
  empty.total.weeks = [none, none, none];
  assert.match(inShort(empty)[0]!, /No centre has a booking/);
});

test("figures that were made earlier say so, and name what is missing", async () => {
  const ready = { ...network(), oldest_at: "2026-12-24T07:40:00Z", waiting: 2 };
  const page = await setup(async () => ready);
  assert.match(page.text(), /Figures made ready since .*24/);
  assert.match(page.text(), /2 centres are not on this page yet/);
  page.unmount();
  const live = await setup(async () => network());
  assert.doesNotMatch(live.text(), /made ready|not on this page/);
  live.unmount();
  const [line] = freshness([
    { oldest_at: "2026-12-24T07:40:00Z", waiting: 0 },
    { oldest_at: "2026-12-23T07:40:00Z", waiting: 0 },
  ]);
  assert.match(line!, /23/);
});

test("actions keep their order, name who acts and can be cut to one centre", async () => {
  const page = await setup(async () => network());
  const tasks = () => page.all("[data-action]").map((one) => one.textContent);
  assert.match(tasks()[0]!, /^1\.Birch · Safety1 water loop is on hold/);
  assert.match(tasks()[0]!, /To act: Water Person/);
  assert.match(tasks()[1]!, /^2\.Aspen · Money2 sessions are not invoiced/);
  assert.match(tasks()[1]!, /Nobody here has the role to act/);
  await page.choose("centre", "a/");
  assert.equal(tasks().length, 1);
  assert.match(tasks()[0]!, /^1\.Aspen/);
});

test("centres stand side by side, and nothing recorded is not zero", async () => {
  const page = await setup(async () => network());
  assert.deepEqual(page.row("delivered").slice(1), ["40", "20", "20"]);
  assert.deepEqual(page.row("scans").slice(1), ["75%", "100%", "50%"]);
  assert.equal(page.all("[data-low]").length, 2);
  assert.deepEqual(page.row("station_use").slice(1), ["4", "2", "2"]);
  await page.choose("period", "weeks/2026-12-07");
  assert.deepEqual(page.row("scans").slice(1), ["97.5%", "100%", "95%"]);
  // A running week without any booking is not offered.
  assert.doesNotMatch(page.text(), /so far, so far/);
  const unknown = measures(network()).map((one) => one.value(none));
  assert.ok(unknown.every((value) => value === null));
  const unpriced: Figures = {
    ...none,
    centres: 1,
    booked: 2,
    delivered: 2,
    billing_unknown: 2,
  };
  const row = (code: string) =>
    measures(network()).find((one) => one.code === code)!;
  const worth = row("expected_minor/INR");
  assert.equal(worth.value(unpriced), null);
  // No invoice and no expense is a known zero. The agreed rate is not.
  assert.equal(row("expenses_minor/INR").value(unpriced), 0);
  assert.equal(row("invoiced_minor/INR").value(unpriced), 0);
  const priced = week(1, 1).money[0]!;
  // An invoice or an expense gives the currency a row. Its expected amount is
  // only the sessions that have a price, or zero, and that is not the whole.
  const mixed: Figures = {
    ...unpriced,
    money: [{ ...priced, expected_minor: 500000, expenses_minor: 25000 }],
  };
  const zero: Figures = {
    ...unpriced,
    money: [{ ...priced, expected_minor: 0, invoiced_minor: 120000 }],
  };
  assert.equal(worth.value(mixed), null);
  assert.equal(worth.value(zero), null);
  assert.equal(row("invoiced_minor/INR").value(mixed), priced.invoiced_minor);
  assert.equal(row("invoiced_minor/INR").value(zero), 120000);
  assert.equal(row("late_minor/INR").value(mixed), priced.late_minor);
  assert.equal(row("under_minor/INR").value(mixed), priced.under_minor);
  assert.equal(row("over_minor/INR").value(mixed), priced.over_minor);
  assert.equal(row("expenses_minor/INR").value(mixed), 25000);
  assert.equal(row("expenses_minor/INR").value(zero), priced.expenses_minor);
  assert.equal(worth.value(week(1, 1)), 500000);
  // No booking and no money is not zero.
  const closed = { ...none, billing_unknown: 1 };
  assert.equal(worth.value(closed), null);
  assert.equal(row("expenses_minor/INR").value(closed), null);
  assert.equal(row("invoiced_minor/INR").value(closed), null);
  // An approved expense in a period with no booking is still that expense.
  const spent: Figures = {
    ...none,
    money: [
      {
        ...priced,
        expected_minor: 0,
        invoiced_minor: 0,
        late_minor: 0,
        under_minor: 0,
        over_minor: 0,
        expenses_minor: 25000,
      },
    ],
  };
  assert.equal(row("expenses_minor/INR").value(spent), 25000);
  assert.equal(row("invoiced_minor/INR").value(spent), 0);
  assert.equal(worth.value(spent), 0);
});

test("each centre has a chart on the same scale", async () => {
  const page = await setup(async () => network());
  const plots = () => page.all('[role="img"]');
  assert.equal(plots().length, 2);
  assert.match(
    plots()[1]!.getAttribute("aria-label")!,
    /Birch: .* 95%; .* 50%; .*so far unknown$/,
  );
  await page.choose("measure", "delivered");
  const heights = page.all("[data-bar]").map((bar) => bar.style.height);
  assert.deepEqual(heights, ["100%", "100%", "100%", "100%"]);
  await page.choose("span", "months");
  assert.equal(page.all('[data-bar="open"]').length, 2);
});

test("every kind of action has a sentence", () => {
  const kinds = [
    "loop_held",
    "fault_late",
    "follow_up_late",
    "follow_up_missing",
    "reading_missing",
    "invoice_late",
    "invoice_differs",
    "stock_late",
    "expense_waits",
    "stock_correction_waits",
    "handover_late",
  ] as const;
  const one = network().actions[0]!;
  const said = kinds.map((kind) => toDo({ ...one, kind }));
  assert.equal(new Set(said).size, kinds.length);
  assert.match(
    toDo({
      ...one,
      kind: "scans_low",
      percent: "80.0",
      percent_before: "91.5",
    }),
    /^Only 80% .* after 91\.5% the week before/,
  );
});

test("a failed refresh keeps the figures and says so", async () => {
  let fails = false;
  const page = await setup(async () => {
    if (fails) throw new Error("offline");
    return network();
  });
  fails = true;
  page.all("[data-refresh]")[0]!.click();
  await settle();
  assert.match(page.text(), /No answer\. This page may be out of date/);
  assert.equal(page.all("[data-action]").length, 2);
  page.unmount();
  assert.equal(page.text(), "");
});

test("the warning counts each centre that is missing in any of the answers", () => {
  const pages = [
    { waiting: 1, centres: [{}, {}] },
    { waiting: 1, centres: [{}, {}] },
  ];
  // Each answer lacks another one of three, so only one is shown.
  assert.match(freshness(pages, 1)[0]!, /^2 centres are not on this page/);
  assert.deepEqual(freshness([{ waiting: 0, centres: [{}] }], 1), []);
});

test("a centre that stops being ready is never spoken for", async () => {
  const now = network();
  now.actions = [];
  const page = await setup(async () => structuredClone(now));
  assert.match(page.text(), /Nothing waits for anybody/);
  assert.match(page.all("table")[0]!.textContent, /All centres/);
  // Only the number that waits is another one. There are no actions, as before.
  now.waiting = 1;
  now.centres.pop();
  page.all("[data-refresh]")[0]!.click();
  await settle();
  assert.match(
    page.text(),
    /Not counting 1 centre whose figures are not ready: Nothing waits/,
  );
  const table = page.all("table")[0]!.textContent;
  assert.match(table, /Centres that are ready/);
  assert.doesNotMatch(table, /All centres/);
  page.unmount();
});

test("the choice of a centre ends when it is not on the page any more", async () => {
  const now = network();
  now.actions = now.actions.filter((one) => one.site_id === "b");
  const page = await setup(async () => structuredClone(now));
  await page.choose("centre", "a/");
  assert.equal(page.all("[data-action]").length, 0);
  now.waiting = 1;
  now.centres.shift();
  page.all("[data-refresh]")[0]!.click();
  await settle();
  assert.equal(page.all("[data-action]").length, 1);
  page.unmount();
});
