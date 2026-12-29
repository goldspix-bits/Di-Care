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

const { combine, figure, latestOfAll, library, shown } = await import(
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
  adapt: (all: ReturnType<typeof data>) => void = () => undefined,
) {
  const dom = createPage();
  const opened: string[] = [];
  const asked: string[] = [];
  const slow: (() => void)[] = [];
  const all = data();
  adapt(all);
  let fails = false;
  const unmount = mount(dom.root as unknown as HTMLElement, {
    read: async () => {
      if (fails) throw new Error("offline");
      return all.network;
    },
    care: async () => all.care,
    supply: async () => supplies(),
    money: async () => paidFor(),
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
  const empty = await setup(mountGaps, nothing);
  assert.doesNotMatch(empty.text(), /Every centre reaches/);
  assert.match(empty.text(), /No centre has a figure to compare yet/);
  const some = await setup(mountGaps, (all) => {
    for (const one of all.care.centres)
      for (const form of one.typed) if (form) form.totals.catheter_patients = 0;
  });
  assert.doesNotMatch(some.text(), /Every centre reaches/);
  assert.match(some.text(), /centres? with a figure/);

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
  const page = await setup(mountExecutive, ({ network }) => {
    network.actions = [null, "e"].map((entity_id) => ({
      ...network.actions[0]!,
      kind: "loop_held" as const,
      priority: "safety" as const,
      entity_id,
    }));
  });
  assert.match(page.text(), /2 safety tasks wait at 2 centres/);
});
