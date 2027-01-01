import type { PageOperations } from "./page.ts";
import assert from "node:assert/strict";
import test from "node:test";
import type {
  CareFigures,
  Figures,
  MonthRecord,
  Network,
  NetworkCare,
  NetworkMoney,
  NetworkSupply,
  SupplyFigures,
} from "../generated/client.ts";
import { createPage, settle, type FakeElement } from "../testing/page.ts";

const { combine, figure, latest, latestOfAll, library, shown } = await import(
  "./library.ts"
);
const { behind } = await import("./page.ts");
const { mountOneCentre } = await import("./centre.ts");
const { byPayer, mountFinance } = await import("./finance.ts");
const { mountClinical, mountJourney } = await import("./quality.ts");
const { REFERENCES } = await import("./references.ts");
const {
  change,
  missed,
  unknownReach,
  mountBenchmarks,
  mountExecutive,
  mountGaps,
  mountLibrary,
} = await import("./strategy.ts");
const { lasts, mountSupply, supplyInShort, worth } = await import(
  "./supply.ts"
);

const AT = "2026-12-24T08:00:00Z";
const none: CareFigures = {
  centres: 0,
  booked: 0,
  delivered: 0,
  shortened: 0,
  missed: 0,
  cancelled: 0,
  timed: 0,
  four_hours: 0,
  minutes: 0,
  causes: [],
  patients: 0,
  patients_missed: 0,
  patient_weeks: 0,
  patient_weeks_three: 0,
  lost: 0,
  followed: 0,
  closed: 0,
  closed_in_time: 0,
  rebooked: 0,
  shifts: 0,
  shifts_counted: 0,
  shifts_short: 0,
  staff_present: 0,
  staff_needed: 0,
  care_days: 0,
  water_days: 0,
  water_readings: 0,
  water_over: 0,
  holds: 0,
  holds_released: 0,
  hold_hours: "0.0",
  station_hours: "0.0",
  fault_hours: "0.0",
  repairs: 0,
  repair_hours: "0.0",
  uses: 0,
  reuses: 0,
  uses_over_five: 0,
  reuse_tests: 0,
  reuse_tests_failed: 0,
};
/** Of so many booked sessions, some are missed, and all others last four hours. */
const care = (booked: number, lost: number): CareFigures => ({
  ...none,
  centres: 1,
  booked,
  delivered: booked - lost,
  missed: lost,
  timed: booked - lost,
  four_hours: booked - lost,
  causes: lost ? [{ state: "missed", cause: "travel", count: lost }] : [],
  patients: 10,
  patients_missed: lost,
  lost,
  followed: lost,
  care_days: 6,
  water_days: 6,
  station_hours: "100.0",
  fault_hours: "5.0",
});
const add = (a: CareFigures, b: CareFigures): CareFigures =>
  Object.fromEntries(
    Object.entries(a).map(([name, value]) => {
      const other = b[name as keyof CareFigures];
      if (name === "causes") return [name, [...a.causes, ...b.causes]];
      return [
        name,
        typeof value === "string"
          ? String(Number(value) + Number(other))
          : (value as number) + (other as number),
      ];
    }),
  ) as CareFigures;
const paid = (one: CareFigures): Figures => ({
  centres: one.centres,
  booked: one.booked,
  delivered: one.delivered,
  missed: one.missed,
  cancelled: 0,
  scanned: one.delivered,
  unrecorded: 0,
  station_days: 0,
  fault_hours: "0.0",
  billing_matched: 0,
  billing_differs: 0,
  billing_late: 0,
  billing_unknown: 0,
  money: one.centres
    ? [
        {
          currency: "INR",
          expected_minor: 100000,
          invoiced_minor: 90000,
          late_minor: 10000,
          under_minor: 0,
          over_minor: 0,
          expenses_minor: 0,
        },
      ]
    : [],
  used: [],
});

const weeks = [
  { start: "2026-12-07", end: "2026-12-13", complete: true },
  { start: "2026-12-14", end: "2026-12-20", complete: true },
  { start: "2026-12-21", end: "2026-12-27", complete: false },
];
const months = [
  { start: "2026-10-01", end: "2026-10-31", complete: true },
  { start: "2026-11-01", end: "2026-11-30", complete: true },
  { start: "2026-12-01", end: "2026-12-31", complete: false },
];
const typed = (infections: number, days: number): MonthRecord => ({
  month: "2026-11-01",
  revision: 1,
  recorded_at: AT,
  recorded_by: "somebody",
  totals: {
    infections,
    catheter_days: days,
    patients: 100,
    catheter_patients: 10,
    complaints: 0,
    complaints_closed: 0,
  },
});
const rows = [
  {
    name: "Aspen",
    site_id: "a",
    weeks: [care(20, 2), care(20, 1), none],
    typed: [typed(1, 1000), typed(1, 1000), null],
  },
  {
    name: "Birch",
    site_id: "b",
    weeks: [care(10, 1), care(10, 5), none],
    typed: [typed(8, 1000), null, null],
  },
];
const stock = (short: number): SupplyFigures => ({
  stock_days: 6,
  short_days: short,
  repairs: 2,
  repairs_in_time: 1,
});
function supplies(): NetworkSupply {
  const item = {
    base_unit: "each",
    used: "48",
    care_days: 24,
    essential: true,
    short_days: 0,
  };
  return {
    as_of: AT,
    weeks,
    months,
    total: { weeks: [0, 1, 0].map(stock), months: [0, 1, 0].map(stock) },
    centres: rows.map(({ name, site_id }) => ({
      site_id,
      entity_id: null,
      name,
      today: "2026-12-24",
      trend: {
        weeks: [0, site_id === "b" ? 1 : 0, 0].map(stock),
        months: [0, site_id === "b" ? 1 : 0, 0].map(stock),
      },
      items: [
        { ...item, code: "TUBE", usable: site_id === "b" ? "5" : "60" },
        { ...item, code: "SALT", usable: null },
      ],
      expiring:
        site_id === "b"
          ? [
              ["OLD", "2026-12-20", 100],
              ["SOON", "2027-01-10", 200],
              ["LATER", "2027-02-20", null],
            ].map(([lot_code, expiry, value]) => ({
              item_code: "TUBE",
              base_unit: "each",
              lot_code: lot_code as string,
              expiry: expiry as string,
              quantity: "3",
              value_minor: value === null ? null : Number(value) * 100,
              currency: value === null ? null : "INR",
            }))
          : [],
      machines:
        site_id === "b"
          ? [
              {
                name: "Bay 1",
                faults: 2,
                repairs: 1,
                repair_hours: "9.0",
                open_since: "2026-12-23T08:00:00Z",
                due_at: "2026-12-23T12:00:00Z",
              },
            ]
          : [],
    })),
  };
}
function paidFor(): NetworkMoney {
  const each = {
    payers: [
      {
        payer: "SCHEME",
        currency: "INR",
        sessions: 4,
        expected_minor: 100000,
        late_minor: 10000,
        under_minor: 0,
        over_minor: 0,
      },
    ],
    reasons: [{ reason: "invoice_amount" as const, count: 2 }],
    without_price: 1,
  };
  return {
    as_of: AT,
    weeks,
    months,
    centres: rows.map(({ name, site_id }) => ({
      site_id,
      entity_id: null,
      name,
      trend: { weeks: [each, each, each], months: [each, each, each] },
      late:
        site_id === "a"
          ? [
              {
                days: "over_30" as const,
                currency: "INR",
                sessions: 3,
                amount_minor: 60000,
              },
            ]
          : [],
    })),
  };
}
function data(): { network: Network; care: NetworkCare } {
  const total = [0, 1, 2].map((n) =>
    add(rows[0]!.weeks[n]!, rows[1]!.weeks[n]!),
  );
  const same = { as_of: AT, weeks, months };
  return {
    network: {
      ...same,
      scan_target: 95,
      total: { weeks: total.map(paid), months: total.map(paid) },
      centres: rows.map((one) => ({
        site_id: one.site_id,
        entity_id: null,
        name: one.name,
        trend: { weeks: one.weeks.map(paid), months: one.weeks.map(paid) },
        last_recorded_at: AT,
      })),
      actions: ["a", "b"].map((site_id) => ({
        kind: "invoice_late" as const,
        priority: "money" as const,
        site_id,
        entity_id: null,
        count: 2,
        due_at: null,
        amounts: [],
        percent: null,
        percent_before: null,
        owners: ["Money Person"],
        owner_by: "role" as const,
      })),
    },
    care: {
      ...same,
      definitions: "awaiting_approval",
      total: { weeks: total, months: total },
      centres: rows.map((one) => ({
        site_id: one.site_id,
        entity_id: null,
        name: one.name,
        stations: 4,
        trend: { weeks: one.weeks, months: one.weeks },
        typed: one.typed,
      })),
    },
  };
}
const both = () => {
  const { network, care } = data();
  return combine(network, care, supplies());
};
const kpi = (code: string) => library("INR").find((one) => one.code === code)!;

async function setup(
  mount: typeof mountJourney,
  other: Partial<Parameters<typeof mountJourney>[1]> = {},
  adapt: (all: ReturnType<typeof data>) => void = () => undefined,
) {
  const dom = createPage();
  const opened: string[] = [];
  const asked: string[] = [];
  const slow: (() => void)[] = [];
  const all = data();
  adapt(all);
  const stock = supplies();
  const paid = paidFor();
  let fails = false;
  const unmount = mount(dom.root as unknown as HTMLElement, {
    read: async () => {
      if (fails) throw new Error("offline");
      return structuredClone(all.network);
    },
    care: async () => structuredClone(all.care),
    supply: async () => structuredClone(stock),
    money: async () => structuredClone(paid),
    lot: async (lot_code) => {
      if (fails) throw new Error("offline");
      asked.push(lot_code);
      if (lot_code === "SLOW") await new Promise<void>((go) => slow.push(go));
      return {
        as_of: AT,
        lot_code,
        found:
          lot_code === "NONE"
            ? []
            : [
                {
                  site_id: "b",
                  entity_id: null,
                  name: "Birch",
                  item_code: "TUBE",
                  base_unit: "each",
                  expiry: "2027-01-10",
                  status: "usable",
                  on_hand: "3",
                  sessions: 7,
                  patients: 5,
                  first_day: "2026-12-01",
                  last_day: "2026-12-06",
                },
              ],
      };
    },
    open: (label) => opened.push(label) > 0,
    ...other,
  });
  await settle();
  const root = dom.root as unknown as FakeElement;
  const find = (selector: string) =>
    root.querySelectorAll(selector) as FakeElement[];
  return {
    find,
    opened,
    asked,
    slow,
    unmount,
    text: () => root.textContent ?? "",
    change: (act: (stock: NetworkSupply) => void) => act(stock),
    answers: { ...all, stock, paid },
    fail: () => {
      fails = true;
    },
    choose: async (field: string, value: string) => {
      const node = find(`[data-field-${field}]`)[0]!;
      node.value = value;
      node.dispatchEvent(new Event("change"));
      await settle();
    },
    type: (field: string, value: string) => {
      const node = find(`[data-field-${field}]`)[0]!;
      node.value = value;
      node.dispatchEvent(new Event("input"));
    },
    row: (code: string) =>
      find(`[data-measure="${code}"]`)[0]!.children.map((c) => c.textContent),
  };
}

test("a rate over all centres adds the parts, and does not average the rates", () => {
  // 95% of 20 and 50% of 10 make 24 of 30.
  assert.equal(latestOfAll(both(), kpi("came")), 80);
  // The centre without a form is left out, and is not a zero.
  assert.equal(latestOfAll(both(), kpi("infections")), 1);
  assert.equal(latestOfAll(both(), kpi("infections"), 1), 4.5);
  assert.equal(latestOfAll(both(), kpi("late_value")), 10);
});

test("nothing recorded is unknown for every measure", () => {
  const empty = {
    figures: paid(none),
    care: none,
    typed: null,
    supply: { stock_days: 0, short_days: 0, repairs: 0, repairs_in_time: 0 },
    money: null,
  };
  for (const one of library("INR").filter((each) => each.parts))
    assert.equal(figure(one, [empty, undefined]), null, one.code);
  assert.equal(shown(kpi("came"), null), "Unknown");
  // Zero of zero complaints has no share.
  assert.equal(latestOfAll(both(), kpi("complaints")), null);
});

test("a change compares only centres that have both figures", () => {
  assert.equal(change(both(), kpi("infections")), "As in the month before");
  assert.match(
    change(both(), kpi("came")),
    /^10 points less than the week bef/,
  );
});

test("the furthest behind depends on what is better, and equals are all named", () => {
  assert.deepEqual(behind(kpi("came"), [90, 50, 50, null]), [1, 2]);
  assert.deepEqual(behind(kpi("came"), [90, 50, 50], "first"), [0]);
  assert.deepEqual(behind(kpi("missed"), [90, 50]), [0]);
  assert.deepEqual(behind(kpi("missed"), [7, 7]), []);
  assert.deepEqual(behind(kpi("missed"), [7, null]), []);
  // Neither good nor bad.
  assert.deepEqual(behind(kpi("deaths"), [1, 0]), []);
});

test("each measure is either worked out or named as a gap", () => {
  const all = library("INR");
  assert.equal(new Set(all.map((one) => one.code)).size, all.length);
  for (const one of all) {
    const known = one.state === "counted" || one.state === "typed";
    // What is only true today has a page, and no figure for a week.
    assert.equal(Boolean(one.parts ?? one.page), known, one.code);
    assert.equal(Boolean(one.gap), !known, one.code);
  }
  for (const one of REFERENCES) {
    assert.match(one.link, /^https:\/\//);
    if (one.kpi) assert.ok(kpi(one.kpi).parts, one.code);
    if (one.reach) assert.notEqual(one.fit, "context", one.code);
  }
});

test("the journey follows booked sessions, for all centres or for one", async () => {
  const page = await setup(mountJourney);
  const steps = (code: string) =>
    page.find(`[data-row="${code}"]`)[0]!.textContent;
  assert.match(steps("booked")!, /30 · 100%/);
  assert.match(steps("delivered")!, /24 · 80%/);
  assert.match(steps("missed/travel")!, /Travel or transport6/);
  await page.choose("where", "b/");
  assert.match(steps("delivered")!, /5 · 50%/);
  assert.match(steps("missed/travel")!, /5$/);
  assert.deepEqual(page.row("came").slice(1), ["80%", "95%", "50%"]);
  assert.ok(page.find('[data-missing="wait"]').length);
});

test("typed totals stand apart and say that nobody approved them yet", async () => {
  const page = await setup(mountClinical);
  assert.match(page.text(), /clinician still has to approve/);
  assert.match(page.text(), /Nothing typed yet by Birch/);
  assert.deepEqual(page.row("infections").slice(1), ["1", "1", "Unknown"]);
  await page.choose("month", "2026-10-01");
  assert.deepEqual(page.row("infections").slice(1), ["4.5", "1", "8"]);
  // The chart of a typed total has months only.
  await page.choose("measure", "infections");
  assert.equal(page.find("[data-bar]").length, 3);
});

test("the library filters by area and state", async () => {
  const page = await setup(mountLibrary);
  const shownNow = () => page.find("[data-kpi]").length;
  assert.equal(shownNow(), library(null).length);
  await page.choose("area", "money");
  await page.choose("state", "none");
  assert.equal(shownNow(), 1);
  assert.match(page.text(), /Claims accepted the first time/);
});

test("gaps name what is short of a published figure and what has no figure", async () => {
  const short = missed(both()).map((one) => one.reference.code);
  assert.deepEqual(short, ["catheters"]);
  const page = await setup(mountGaps);
  assert.equal(page.find("[data-missed]").length, 1);
  const all = page.find("[data-gap]").length;
  await page.choose("urgency", "1");
  const first = page.find("[data-gap]");
  assert.ok(first.length > 0 && first.length < all);
  assert.match(first[0]!.textContent!, /Needs an owner/);
});

test("published figures stand beside ours, with their source and limits", async () => {
  const page = await setup(mountBenchmarks);
  assert.equal(page.find("[data-reference]").length, REFERENCES.length);
  const one = page.find('[data-reference="catheters"]')[0]!;
  assert.match(one.textContent!, /Aspen 10% · Birch Unknown.*▼ Aspen does not/);
  assert.match(
    page.find('[data-reference="survival"]')[0]!.textContent!,
    /Not measured yet/,
  );
  await page.choose("fit", "same");
  assert.equal(page.find("[data-reference]").length, 3);
});

test("the CEO sees signals, one decision of each kind, money and unknowns", async () => {
  const page = await setup(mountExecutive);
  assert.equal(page.find("[data-signal]").length, 6);
  const signal = page.find('[data-signal="infections"]')[0]!.textContent!;
  assert.match(signal, /Without Birch/);
  assert.equal(page.find("[data-decision]").length, 1);
  assert.match(page.text(), /Also at 1 other centre/);
  assert.match(page.text(), /No expense was approved in this month/);
  assert.match(page.text(), /last month at Birch/);
  page.find('[data-open="Strategy and gaps"]')[0]!.click();
  assert.deepEqual(page.opened, ["Strategy and gaps"]);
  page.fail();
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.match(page.text(), /No answer\. This page may be out of date/);
  assert.equal(page.find("[data-signal]").length, 6);
  page.unmount();
  assert.equal(page.text(), "");
});

test("finance shows amounts, the age of late invoices, payers and reasons", async () => {
  const page = await setup(mountFinance);
  assert.match(page.text(), /₹100 \(10%\) is not invoiced in time/);
  assert.match(page.text(), /This is no profit/);
  assert.match(page.row("late_minor/INR")[1]!, /₹100/);
  assert.deepEqual(page.row("without_price").slice(1), ["2", "1", "1"]);
  assert.deepEqual(page.row("over_30/INR").slice(1), [
    "₹600 · 3",
    "₹600 · 3",
    "0",
  ]);
  // Two centres with one payer make one row.
  assert.deepEqual(page.row("SCHEME/INR").slice(1, 4), ["8", "₹2,000", "₹250"]);
  await page.choose("where", "a/");
  assert.deepEqual(page.row("SCHEME/INR").slice(1, 3), ["4", "₹1,000"]);
  assert.match(page.text(), /Another amount than the agreed rate2/);
  assert.equal(page.find("[data-waits]").length, 2);
  // The sum leaves the answer of the server as it was.
  const figures = paidFor().centres[0]!.trend.weeks[0]!;
  byPayer([figures, figures]);
  assert.equal(figures.payers[0]!.sessions, 4);
});

test("stock says how long it lasts and what expires, and never guesses", async () => {
  const [tube, salt] = supplies().centres[0]!.items;
  assert.equal(lasts(tube!), 30);
  assert.equal(lasts(salt!), null);
  assert.equal(lasts({ ...tube!, used: "0" }), null);
  assert.equal(worth([]), "0");
  const page = await setup(mountSupply);
  assert.match(page.text(), /Birch \(16\.7%\) did not have an essential item/);
  assert.deepEqual(page.row("TUBE/each").slice(1), [
    "60 · 30 days",
    "5 · 2 days",
  ]);
  assert.deepEqual(page.row("SALT/each").slice(1), ["Unknown", "Unknown"]);
  assert.deepEqual(page.row("expired").slice(1), ["0", "₹100 · 1 lot"]);
  assert.deepEqual(page.row("to_90").slice(1), ["0", "1 lot"]);
  assert.match(page.text(), /Expired on/);
  assert.match(page.text(), /Out since .*, late/);
  assert.deepEqual(page.row("stock_short").slice(1), ["8.3%", "0%", "16.7%"]);
});

test("held stock is shown as expiring and is not stock that can move", async () => {
  const lot = (
    lot_code: string,
    expiry: string,
    value_minor: number,
    on_hold = false,
  ) => ({
    item_code: "TUBE",
    base_unit: "each",
    lot_code,
    expiry,
    quantity: "4",
    value_minor,
    currency: "INR",
    on_hold,
  });
  const summary = (page: Awaited<ReturnType<typeof setup>>) =>
    page
      .find("[data-short]")
      .map((one) => one.textContent)
      .join("\n");
  const held = await setup(mountSupply);
  held.change((stock) => {
    for (const one of stock.centres) one.expiring = [];
    stock.centres[0]!.expiring = [
      lot("HELD", "2026-12-20", 40000, true),
      lot("GONE", "2026-12-01", 20000, true),
    ];
    stock.as_of = "2026-12-24T12:00:00Z";
  });
  held.find("[data-refresh]")[0]!.click();
  await settle();
  const only = summary(held);
  assert.doesNotMatch(only, /Nothing in stock expires/);
  assert.match(only, /cannot move/);
  assert.doesNotMatch(only, /₹/);
  assert.match(held.text(), /HELD/);
  assert.match(held.text(), /GONE/);
  assert.match(held.text(), /On hold, so it cannot move/);
  assert.match(held.row("expired").slice(1).join(" "), /on hold/);
  assert.doesNotMatch(held.row("expired").join(" "), /₹/);
  held.unmount();

  const mixed = await setup(mountSupply);
  mixed.change((stock) => {
    for (const one of stock.centres) one.expiring = [];
    stock.centres[0]!.expiring = [lot("HELD", "2026-12-20", 40000, true)];
    stock.centres[1]!.expiring = [lot("FREE", "2027-01-10", 10000)];
    stock.as_of = "2026-12-24T12:00:00Z";
  });
  mixed.find("[data-refresh]")[0]!.click();
  await settle();
  const both = summary(mixed);
  assert.match(both, /₹100/);
  assert.match(both, /cannot move/);
  assert.doesNotMatch(both, /₹500|₹400/);
  mixed.unmount();
});

test("a lot is looked up at every centre, and no answer is not a zero", async () => {
  const page = await setup(mountSupply);
  const find = async () => {
    page.find("[data-find-lot]")[0]!.click();
    await settle();
  };
  await find();
  assert.match(page.text(), /Type a lot number first/);
  page.type("lot", " L7 ");
  await find();
  assert.deepEqual(page.asked, ["L7"]);
  assert.match(
    page.text(),
    /Lot L7: 7 sessions used it\. It is not on hold at Birch/,
  );
  page.type("lot", "NONE");
  await find();
  assert.match(page.text(), /No centre has a lot NONE/);
  assert.doesNotMatch(page.text(), /7 sessions/);
  page.fail();
  page.type("lot", "L8");
  await find();
  assert.match(page.text(), /Nobody knows yet who used this lot/);
});

test("the answer about a lot is shown, also when somebody types on", async () => {
  const page = await setup(mountSupply);
  const find = async () => {
    page.find("[data-find-lot]")[0]!.click();
    await settle();
  };
  page.type("lot", "SLOW");
  await find();
  page.type("lot", "SLOW2");
  page.slow[0]!();
  await settle();
  assert.match(page.text(), /Lot SLOW: 7 sessions used it/);
  assert.doesNotMatch(page.text(), /Looking at every centre/);
  // A late answer never replaces the one that was asked for after it.
  page.type("lot", "SLOW");
  await find();
  page.type("lot", "NONE");
  await find();
  page.slow[1]!();
  await settle();
  assert.match(page.text(), /No centre has a lot NONE/);
});

test("one centre stands beside all centres, and another can be chosen", async () => {
  const page = await setup(mountOneCentre);
  assert.match(page.text(), /What waits: Aspen/);
  assert.equal(page.find("[data-waits]").length, 1);
  assert.deepEqual(page.row("came").slice(1), ["95%", "80%", "95%", "Week"]);
  await page.choose("centre", "b/");
  assert.match(page.text(), /What waits: Birch/);
  assert.deepEqual(page.row("came").slice(1), ["50%", "80%", "95%", "Week"]);
  assert.deepEqual(page.row("infections").slice(1, 3), ["Unknown", "1"]);
  assert.deepEqual(page.row("TUBE/each").slice(1), ["5 · 2 days"]);
  assert.equal(page.find('[data-chart="Aspen"]').length, 0);
  assert.equal(page.find("[data-chart]").length, 2);
});

test("the answer about a lot is shown, also when somebody types on", async () => {
  const page = await setup(mountSupply);
  const find = async () => {
    page.find("[data-find-lot]")[0]!.click();
    await settle();
  };
  page.type("lot", "SLOW");
  await find();
  page.type("lot", "SLOW2");
  page.slow[0]!();
  await settle();
  assert.match(page.text(), /Lot SLOW: 7 sessions used it/);
  assert.doesNotMatch(page.text(), /Looking at every centre/);
  // A late answer never replaces the one that was asked for after it.
  page.type("lot", "SLOW");
  await find();
  page.type("lot", "NONE");
  await find();
  page.slow[1]!();
  await settle();
  assert.match(page.text(), /No centre has a lot NONE/);
});

test("no page says that every centre is fine while one is unknown", async () => {
  const nothing = (all: ReturnType<typeof data>) => {
    for (const one of all.care.centres) {
      one.trend = { weeks: [none, none, none], months: [none, none, none] };
      one.typed = [null, null, null];
    }
  };
  const empty = await setup(mountGaps, {}, nothing);
  assert.doesNotMatch(empty.text(), /Every centre reaches/);
  const some = await setup(mountGaps, {}, (all) => {
    for (const one of all.care.centres)
      for (const form of one.typed) if (form) form.totals.catheter_patients = 0;
  });
  assert.doesNotMatch(some.text(), /Every centre reaches/);
  assert.match(some.text(), /unknown at/);

  const { network, care } = data();
  const supply = supplies();
  supply.total.months[1] = stock(0);
  for (const [n, centre] of supply.centres.entries())
    centre.trend.months[1] = { ...stock(0), stock_days: n ? 0 : 6 };
  const line = supplyInShort(combine(network, care, supply))[0]!;
  assert.doesNotMatch(line, /every centre had/);
  assert.match(line, /Unknown at Birch/);
});

test("a day that changes between two answers moves no week", () => {
  const { network, care } = data();
  // The second answer came after midnight and starts a week later.
  care.weeks = care.weeks.slice(1);
  for (const one of care.centres) one.trend.weeks = one.trend.weeks.slice(1);
  const place = combine(network, care, supplies()).places[1]!;
  assert.equal(place.weeks[0], undefined);
  assert.equal(place.weeks[1]!.care.missed, 5);
});

test("safety tasks of two entities at one site are two places", async () => {
  const page = await setup(mountExecutive, {}, ({ network }) => {
    network.actions = [null, "e"].map((entity_id) => ({
      ...network.actions[0]!,
      kind: "loop_held" as const,
      priority: "safety" as const,
      entity_id,
    }));
  });
  assert.match(page.text(), /2 safety tasks wait at 2 centres/);
});

test("a station of two entities counts once in the total of their hours", () => {
  const { network, care } = data();
  // Two entities of one site share all four stations, and one was out of use.
  for (const all of [network.centres, care.centres])
    all.forEach((one, n) => {
      one.site_id = "a";
      one.entity_id = `e${n}`;
    });
  const stock = supplies();
  stock.centres.forEach((one, n) => {
    one.site_id = "a";
    one.entity_id = `e${n}`;
  });
  const hours = (one: CareFigures, all: string, out: string): CareFigures => ({
    ...one,
    station_hours: all,
    fault_hours: out,
  });
  for (const one of care.centres)
    one.trend.weeks = one.trend.weeks.map((w) => hours(w, "200.0", "100.0"));
  care.total.weeks = care.total.weeks.map((w) => hours(w, "200.0", "100.0"));
  care.centres[1]!.trend.weeks = care.centres[1]!.trend.weeks.map((w) =>
    hours(w, "100.0", "100.0"),
  );
  const found = combine(network, care, stock);
  assert.equal(latestOfAll(found, kpi("availability")), 50);
  assert.equal(change(found, kpi("availability")), "As in the week before");
  // With only some of the entities, nobody knows what was counted twice.
  const third = { ...care.centres[1]!, entity_id: "e2" };
  const part = combine(
    network,
    { ...care, centres: [...care.centres, third] },
    stock,
  );
  assert.equal(latestOfAll(part, kpi("availability")), null);
  // One entity alone is what it is.
  assert.equal(figure(kpi("availability"), [found.places[0]!.weeks[1]]), 50);
});

test("a new answer is drawn, also if only one page has one", async () => {
  const page = await setup(mountSupply);
  const { find, text } = page;
  assert.doesNotMatch(text(), /Newtown/);
  page.change((all) => {
    all.as_of = "2026-12-24T09:59:00Z";
    all.centres[1]!.name = "Newtown";
    all.centres[1]!.machines[0]!.name = "Newtown bay";
  });
  find("[data-refresh]")[0]!.click();
  await settle();
  assert.match(text(), /Newtown bay/);
});

/** The last centre of each answer is not ready yet. */
function lose(answers: { centres: unknown[]; waiting?: number }[]): void {
  for (const one of answers) {
    one.centres.pop();
    one.waiting = 1;
  }
}

test("stock whose amount nobody knows is never called absent", async () => {
  const page = await setup(mountSupply);
  const { stock } = page.answers;
  for (const one of stock.centres) one.expiring = [];
  stock.centres[1]!.expiring_unknown = [
    { item_code: "TUBE", lot_code: "L7", expiry: "2027-01-10" },
    { item_code: "SALT", lot_code: "L8", expiry: null },
  ];
  stock.as_of = "2026-12-24T12:00:00Z";
  page.find("[data-refresh]")[0]!.click();
  await settle();
  const place = stock.centres[1]!.name;
  assert.doesNotMatch(page.text(), /Nothing in stock expires/);
  for (const said of [
    page.find("[data-short]").map((one) => one.textContent),
    page.find("p").map((one) => one.textContent),
  ])
    assert.ok(
      said.some((one) =>
        one.includes(`2 lots whose amount or date is not known (${place})`),
      ),
      said.join("|"),
    );
  const [dated, undated] = page
    .find("[data-unsure]")
    .map((one) => one.textContent);
  assert.ok(
    dated!.startsWith(`TUBE, lot L7${place}: amount not known. Expires on `),
  );
  assert.equal(undated, `SALT, lot L8${place}: date not known.`);
});

test("no cell says zero beside stock whose amount nobody knows", async () => {
  const page = await setup(mountSupply);
  const { stock } = page.answers;
  const lot = { item_code: "TUBE", lot_code: "L7" };
  stock.centres[0]!.expiring_unknown = [
    { ...lot, expiry: "2026-12-01" },
    { ...lot, expiry: null },
  ];
  stock.centres[1]!.expiring_unknown = [{ ...lot, expiry: "2026-12-01" }];
  stock.as_of = "2026-12-24T12:00:00Z";
  page.find("[data-refresh]")[0]!.click();
  await settle();
  const table = page
    .find("table")
    .find((one) => one.textContent.includes("Already expired"))!;
  const rows = (table.querySelectorAll("tr") as FakeElement[]).map((row) =>
    (row.querySelectorAll("td") as FakeElement[]).map((one) => one.textContent),
  );
  const [, expired, soon, , undated] = rows;
  assert.equal(expired![0], "1 lot, amount not known");
  assert.match(expired![1]!, /1 lot · 1 lot, amount not known$/);
  assert.equal(soon![0], "0");
  assert.deepEqual(undated, ["1 lot, amount not known", "0"]);
});

test("no page says that there is nothing while a centre is not ready", async () => {
  const page = await setup(mountSupply);
  const { network, care, stock, paid } = page.answers;
  for (const one of stock.centres) {
    one.expiring = [];
    one.machines = [];
  }
  lose([network, care, stock, paid]);
  page.find("[data-refresh]")[0]!.click();
  await settle();
  const said = page.find("[data-short]").map((one) => one.textContent);
  assert.equal(said.length, 3);
  for (const line of said)
    assert.match(line, /^Not counting 1 centre whose figures are not ready: /);
  for (const table of page.find("table"))
    assert.doesNotMatch(table.textContent, /All centres/);
  const lines = page.find("p").map((one) => one.textContent);
  for (const nothing of ["Nothing in stock expires", "No machine had a fault"])
    for (const line of lines.filter((one) => one.includes(nothing)))
      assert.match(line, /^Not counting 1 centre/);
  // Every card with figures says so as well.
  assert.ok(
    lines.filter((one) => one?.startsWith("1 centre is not counted here"))
      .length > 3,
  );
});

test("a page without any figures that are ready says nothing about the centres", async () => {
  const page = await setup(mountSupply);
  const { network, care, stock, paid } = page.answers;
  for (const one of [network, care, stock, paid]) {
    one.waiting = one.centres.length;
    one.centres.length = 0;
  }
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.equal(page.find("[data-short]").length, 0);
  assert.doesNotMatch(page.text(), /Nothing in stock|No machine/);
  assert.match(page.text(), /No figures are ready yet/);
});

test("answers about different centres are never added up on one page", async () => {
  const page = await setup(mountFinance);
  const before = page.text();
  assert.match(before, /late/);
  // The stock of one centre is not ready, and its invoices are.
  lose([page.answers.stock]);
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.equal(page.find("[data-short]").length, 0);
  assert.doesNotMatch(page.text(), /No invoice is late/);
  assert.equal(page.find("table").length, 0);
  assert.match(page.text(), /being renewed/);
});

test("ready figures of two moments are never put together on one page", async () => {
  const page = await setup(mountFinance);
  const all = Object.values(page.answers) as {
    as_of: string;
    oldest_at?: string | null;
  }[];
  const refresh = async () => {
    page.find("[data-refresh]")[0]!.click();
    await settle();
  };
  for (const one of all)
    Object.assign(one, { oldest_at: AT, as_of: "2026-12-24T10:00:00Z" });
  await refresh();
  assert.ok(page.find("table").length > 0);
  // The overview still has the invoice as late, and the money page does not.
  page.answers.paid.as_of = "2026-12-24T10:00:30Z";
  await refresh();
  assert.equal(page.find("table").length, 0);
  assert.match(page.text(), /being renewed/);
});

test("a figure that is unknown never counts as reached", async () => {
  const page = await setup(mountGaps);
  const refresh = async () => {
    page.find("[data-refresh]")[0]!.click();
    await settle();
  };
  // Nobody typed the totals of the month, so the water tests are unknown.
  for (const one of page.answers.care.centres) one.typed = [null, null, null];
  page.answers.care.as_of = "2026-12-24T12:00:00Z";
  await refresh();
  assert.deepEqual(
    page.find("[data-missed]").map((one) => one.textContent),
    [],
  );
  assert.doesNotMatch(page.text(), /Every centre reaches/);
  assert.match(page.text(), /No figure that is known falls short/);
  const unknown = page.find("[data-unknown]").map((one) => one.textContent);
  assert.ok(
    unknown.some((one) => one?.includes("Aspen and Birch")),
    `${unknown}`,
  );
  const table = await setup(mountBenchmarks);
  const one = table.find('[data-reference="catheters"]')[0]!;
  assert.match(one.textContent, /Unknown at Birch/);
});

test("answers from both sides of midnight are never put together", async () => {
  // A new week began between two answers, so each starts one week later.
  const { network, care } = data();
  const next = supplies();
  assert.equal(combine(network, care, next).uneven, false);
  for (const which of ["weeks", "months"] as const) {
    const late = structuredClone(next);
    late[which] = [...late[which].slice(1), { ...late[which][2]!, start: "z" }];
    assert.equal(combine(network, care, late).uneven, true);
  }
});

test("what one centre or a search says does not depend on another centre", async () => {
  const lots = await setup(mountSupply);
  const { network, care, stock, paid } = lots.answers;
  lose([network, care, stock, paid]);
  lots.find("[data-refresh]")[0]!.click();
  await settle();
  const card = (of: typeof lots, heading: string) =>
    of
      .find("h2")
      .filter((one) => one.textContent.startsWith(heading))
      .map((one) => one.parentNode!.textContent);
  const search = () => card(lots, "Which sessions used a lot?");
  assert.equal(search().length, 1);
  assert.doesNotMatch(search()[0]!, /not counted here/);
  // The search asks the centres themselves, also when nothing is ready.
  for (const one of [network, care, stock, paid]) one.centres.length = 0;
  network.as_of = "2026-12-24T12:00:00Z";
  lots.find("[data-refresh]")[0]!.click();
  await settle();
  assert.equal(search().length, 1);

  const page = await setup(mountOneCentre);
  page.answers.network.actions = [];
  lose(Object.values(page.answers));
  page.find("[data-refresh]")[0]!.click();
  await settle();
  const [waits] = card(page, "What waits");
  assert.match(waits!, /: AspenNothing waits for anybody\.$/);
});

type Lots = Awaited<ReturnType<NonNullable<PageOperations["lot"]>>>;
const lotOf = async (
  lot_code: string,
  ...rows: Partial<Lots["found"][number]>[]
): Promise<Lots> => ({
  as_of: AT,
  lot_code,
  found: rows.map((one) => ({
    site_id: "b",
    entity_id: null,
    name: "Birch",
    item_code: "TUBE",
    base_unit: "each",
    expiry: "2027-01-10",
    status: "usable",
    on_hand: "3",
    sessions: 1,
    patients: 1,
    first_day: null,
    last_day: null,
    ...one,
  })),
});

test("a recalled lot that may be on the shelf is named as not on hold", async () => {
  // A count found some, although the records say that nothing is left.
  for (const [status, on_hand, warns] of [
    ["unknown", "0", true],
    ["unknown", "-1", true],
    ["unknown", null, true],
    ["usable", "0", false],
    ["expired", "2", true],
    ["held", "2", false],
  ] as const) {
    const page = await setup(mountSupply, {
      lot: (code) => lotOf(code, { status, on_hand }),
    });
    page.type("lot", "L7");
    page.find("[data-find-lot]")[0]!.click();
    await settle();
    const says = page.find("[data-lot-total]")[0]!.textContent;
    assert.equal(says.includes("It is not on hold at Birch"), warns, says);
  }
});

test("a hold and a count that differs are known whatever the state says", async () => {
  for (const [change, warns, state] of [
    [
      { status: "expired", on_hand: "2", on_hold: true },
      false,
      "Expired, on hold",
    ],
    [{ status: "held", on_hand: "2", on_hold: true }, false, "On hold"],
    // The last count found some that are not on record.
    [
      { status: "usable", on_hand: "0", amount_unknown: true },
      true,
      "Can be used",
    ],
    [
      { status: "expired", on_hand: "0", amount_unknown: true },
      true,
      "Expired",
    ],
    [{ status: "expired", on_hand: "0" }, false, "Expired"],
  ] as const) {
    const page = await setup(mountSupply, {
      lot: (code) => lotOf(code, change),
    });
    page.type("lot", "L7");
    page.find("[data-find-lot]")[0]!.click();
    await settle();
    const says = page.find("[data-lot-total]")[0]!.textContent;
    assert.equal(says.includes("It is not on hold at Birch"), warns, says);
    const cells = page.find("td").map((one) => one.textContent);
    assert.ok(cells.includes(state), cells.join("|"));
    const unknown = "amount_unknown" in change;
    assert.equal(cells.includes("0 each"), !unknown && change.on_hand === "0");
  }
});

test("sessions of two items with the same lot number are not added up", async () => {
  const page = await setup(mountSupply, {
    lot: (code) => lotOf(code, { sessions: 3 }, { item_code: "SALT" }),
  });
  page.type("lot", "L7");
  page.find("[data-find-lot]")[0]!.click();
  await settle();
  const says = page.find("[data-lot-total]").map((one) => one.textContent);
  assert.match(says[0]!, /TUBE: 3 sessions used it.*SALT: 1 session used it/);
});

test("a late failure of an older search says nothing about the newer one", async () => {
  let fail = (_: Error): void => {};
  const page = await setup(mountSupply, {
    lot: (code) =>
      code === "L1"
        ? new Promise((_, reject) => {
            fail = reject;
          })
        : lotOf(code, {}),
  });
  for (const code of ["L1", "L2"]) {
    page.type("lot", code);
    page.find("[data-find-lot]")[0]!.click();
    await settle();
  }
  fail(new Error("offline"));
  await settle();
  assert.equal(page.find("[data-lot-note]").length, 0);
  assert.match(page.text(), /Lot L2/);
});

test("no use after the fifth is only known if the uses are recorded", async () => {
  const name = "Uses of a dialyzer after the fifth";
  const places = (change: { uses: number; over: number; without: number }) => {
    const { network, care } = structuredClone(data());
    for (const one of care.centres)
      for (const own of [...one.trend.weeks, ...one.trend.months])
        Object.assign(own, { uses: change.uses, uses_over_five: change.over });
    for (const one of network.centres)
      for (const own of [...one.trend.weeks, ...one.trend.months])
        own.unrecorded = change.without;
    const all = combine(network, care, supplies());
    return {
      unknown: unknownReach(all).some((one) => one.kpi.name === name),
      missed: missed(all).some((one) => one.kpi.name === name),
    };
  };
  const [unknown, reached, short] = [
    { unknown: true, missed: false },
    { unknown: false, missed: false },
    { unknown: false, missed: true },
  ];
  assert.deepEqual(places({ uses: 0, over: 0, without: 0 }), unknown);
  assert.deepEqual(places({ uses: 9, over: 0, without: 1 }), unknown);
  assert.deepEqual(places({ uses: 9, over: 0, without: 0 }), reached);
  assert.deepEqual(places({ uses: 9, over: 1, without: 1 }), short);
});

test("less than a figure means less, and not the same", () => {
  const { network, care } = structuredClone(data());
  for (const one of care.centres)
    for (const month of one.typed)
      if (month) month.totals.catheter_patients = 7;
  const short = missed(combine(network, care, supplies()));
  assert.ok(short.some((one) => one.reference.code === "catheters"));
});

test("an item is only in every kit where each centre has it so", async () => {
  const page = await setup(mountSupply);
  page.answers.stock.centres[0]!.items[0]!.essential = false;
  page.answers.stock.as_of = "2026-12-24T12:00:00Z";
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.match(page.text(), /TUBE, each \(in every kit at Birch\)/);
  assert.match(page.text(), /SALT, each \(in every kit\)/);
});

test("a missing scan is no zero, wherever the figure stands", () => {
  const { network, care } = structuredClone(data());
  const [aspen, birch] = care.centres;
  const own = kpi("uses_over_five");
  for (const which of ["weeks", "months"] as const) {
    for (const one of aspen!.trend[which]) Object.assign(one, { uses: 0 });
    for (const one of birch!.trend[which]) Object.assign(one, { uses: 9 });
  }
  const all = combine(network, care, supplies());
  assert.deepEqual(latest(all, own), [null, 0]);
  // Nobody knows the sum either. A use that is recorded always counts.
  assert.equal(latestOfAll(all, own), null);
  for (const which of ["weeks", "months"] as const)
    for (const one of birch!.trend[which]) one.uses_over_five = 1;
  assert.equal(latestOfAll(combine(network, care, supplies()), own), 1);
});

test("only the newest search for a lot is shown", async () => {
  const answers: ((found: Lots) => void)[] = [];
  const page = await setup(mountSupply, {
    lot: () => new Promise((resolve) => answers.push(resolve)),
  });
  page.type("lot", "L7");
  for (const _ of "12") {
    page.find("[data-find-lot]")[0]!.click();
    await settle();
  }
  // The hold was lifted between the two, and the older answer comes last.
  answers[1]!(await lotOf("L7", { status: "usable" }));
  await settle();
  answers[0]!(await lotOf("L7", { status: "held" }));
  await settle();
  assert.match(page.text(), /It is not on hold at Birch/);
});

test("a refresh asks for the lot again", async () => {
  let status: "held" | "usable" = "held";
  const page = await setup(mountSupply, {
    lot: (code) => lotOf(code, { status }),
  });
  page.type("lot", "L7");
  page.find("[data-find-lot]")[0]!.click();
  await settle();
  assert.doesNotMatch(page.text(), /It is not on hold/);
  // The centre lifts the hold.
  status = "usable";
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.match(page.text(), /It is not on hold at Birch/);
  // Something else is typed by now, so the old result goes.
  page.type("lot", "L8");
  page.find("[data-refresh]")[0]!.click();
  await settle();
  assert.equal(page.find("[data-lot-total]").length, 0);
});
