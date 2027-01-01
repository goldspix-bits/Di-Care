import type { Action, Figures, Network } from "../generated/client.ts";

export type Span = "weeks" | "months";
export type Measure = {
  code: string;
  label: string;
  // Null means that nobody knows.
  value: (one: Figures) => number | null;
  show: (value: number) => string;
  // Drawn in the chart, with its fixed upper end if it has one.
  chart: boolean;
  top?: number;
};

const whole = (value: number): string => value.toLocaleString();
const tenth = (value: number): string =>
  value.toLocaleString(undefined, { maximumFractionDigits: 1 });
const share = (part: number, all: number): number | null =>
  all ? (100 * part) / all : null;
const percent = (value: number): string => `${tenth(value)}%`;

const many = (n: number): string => (n === 1 ? "1 centre" : `${n} centres`);
/** A sentence about all centres. It must not speak for those that are not ready. */
export const partly = (missing: number, text: string): string =>
  missing
    ? `Not counting ${many(missing)} whose figures are not ready: ${text}`
    : text;
/** The name for a sum over the centres. */
export const everyone = (missing: number): string =>
  missing ? "Centres that are ready" : "All centres";
/** How many centres are not in every answer of a page. */
export function missingFrom(
  pages: { waiting?: number; centres?: unknown[] }[],
  shown?: number,
): number {
  const some = Math.max(0, ...pages.map((one) => one.waiting ?? 0));
  const all = pages.map(
    (one) => (one.waiting ?? 0) + (one.centres?.length ?? 0),
  );
  return some && shown !== undefined
    ? Math.max(some, ...all.map((n) => n - shown))
    : some;
}

/** A job can keep the figures ready. Then the page says from when they are. */
export function freshness(
  pages: {
    oldest_at?: string | null;
    waiting?: number;
    centres?: unknown[];
  }[],
  // A page shows only the centres that are in every answer.
  shown?: number,
): string[] {
  const made = pages.flatMap((one) => one.oldest_at ?? []).map(Date.parse);
  const waiting = missingFrom(pages, shown);
  return [
    ...(made.length
      ? [
          `Figures made ready since ${new Date(Math.min(...made)).toLocaleString()}.`,
        ]
      : []),
    ...(waiting
      ? [
          `${many(waiting)} ${waiting === 1 ? "is" : "are"} not on this page yet, because the figures are not ready.`,
        ]
      : []),
  ];
}

export function money(minor: number, currency: string): string {
  const style = { style: "currency", currency } as const;
  const digits =
    new Intl.NumberFormat(undefined, style).resolvedOptions()
      .maximumFractionDigits ?? 2;
  return new Intl.NumberFormat(undefined, {
    ...style,
    maximumFractionDigits: 0,
  }).format(minor / 10 ** digits);
}

const CASH = [
  ["expected_minor", "Value of the care at agreed rates"],
  ["invoiced_minor", "Invoiced"],
  ["late_minor", "Not invoiced in time"],
  ["under_minor", "Invoiced too little"],
  ["over_minor", "Invoiced too much"],
  ["expenses_minor", "Approved expenses"],
] as const;
const COUNTERS: Record<string, string> = {
  power: "Electricity",
  machine_hours: "Machine hours",
};

/** Every row of the comparison. Each currency has rows of its own. */
export function measures(network: Network): Measure[] {
  const all = [...network.total.weeks, ...network.total.months];
  const count = (
    code: "booked" | "delivered" | "missed" | "cancelled" | "unrecorded",
    label: string,
  ): Measure => ({
    code,
    label,
    value: (one) => (one.centres ? one[code] : null),
    show: whole,
    chart: code === "delivered" || code === "missed",
  });
  const currencies = [
    ...new Set(all.flatMap((one) => one.money.map((cash) => cash.currency))),
  ].sort();
  const counters = [
    ...new Map(
      all.flatMap((one) =>
        one.used.map((used) => [`${used.kind}/${used.unit}`, used] as const),
      ),
    ).values(),
  ];
  return [
    count("booked", "Sessions booked"),
    count("delivered", "Sessions delivered"),
    count("missed", "Patient did not come"),
    count("cancelled", "Cancelled"),
    {
      code: "scans",
      label: "Delivered with each dialyzer scanned",
      value: (one) => share(one.scanned, one.delivered),
      show: percent,
      chart: true,
      top: 100,
    },
    count("unrecorded", "Delivered without any dialyzer recorded"),
    {
      code: "station_use",
      label: "Sessions for each station and day of care",
      value: (one) =>
        one.station_days ? one.delivered / one.station_days : null,
      show: tenth,
      chart: true,
    },
    {
      code: "fault_hours",
      label: "Hours with a station out of use",
      value: (one) => (one.centres ? Number(one.fault_hours) : null),
      show: tenth,
      chart: true,
    },
    ...currencies.flatMap((currency) =>
      CASH.map(
        ([code, label]): Measure => ({
          code: `${code}/${currency}`,
          label: currencies.length > 1 ? `${label}, ${currency}` : label,
          value: (one) => {
            const cash = one.money.find((row) => row.currency === currency);
            // An invoice or an expense can open this currency. Its expected
            // amount is then only the priced sessions, or zero.
            if (code === "expected_minor" && one.billing_unknown) return null;
            if (cash) return cash[code];
            // No booking and no money is not zero. No expense is a known zero.
            return one.centres ? 0 : null;
          },
          show: (value) => money(value, currency),
          chart: code !== "invoiced_minor",
        }),
      ),
    ),
    ...counters.flatMap(({ kind, unit }): Measure[] => {
      const amount = (one: Figures): number | null => {
        const found = one.used.find(
          (used) => used.kind === kind && used.unit === unit,
        );
        return found ? Number(found.amount) : null;
      };
      const label = COUNTERS[kind] ?? kind;
      return [
        {
          code: `${kind}/${unit}`,
          label: `${label}, ${unit}`,
          value: amount,
          show: whole,
          chart: false,
        },
        {
          code: `${kind}/${unit}/session`,
          label: `${label} for each delivered session, ${unit}`,
          value: (one) => {
            const used = amount(one);
            return used === null || !one.delivered
              ? null
              : used / one.delivered;
          },
          show: tenth,
          chart: true,
        },
      ];
    }),
  ];
}

export function lastIndex<One>(
  list: One[],
  test: (one: One, n: number) => boolean,
): number {
  for (let n = list.length - 1; n >= 0; n--) if (test(list[n]!, n)) return n;
  return -1;
}

const plural = (count: number, one: string, more: string): string =>
  `${whole(count)} ${count === 1 ? one : more}`;

/** What has to be done, in one sentence. */
export function toDo(action: Action): string {
  const n = action.count;
  switch (action.kind) {
    case "loop_held":
      return `${plural(n, "water loop is", "water loops are")} on hold. No session can start there until somebody releases it.`;
    case "fault_late":
      return `${plural(n, "fault is", "faults are")} past the time to repair.`;
    case "follow_up_late":
      return `${plural(n, "patient waits", "patients wait")} for a late follow-up.`;
    case "follow_up_missing":
      return `${plural(n, "lost session has", "lost sessions have")} no follow-up yet. Give each one an owner.`;
    case "reading_missing":
      return `${plural(n, "water reading is", "water readings are")} missing.`;
    case "invoice_late":
      return `${plural(n, "session is", "sessions are")} not invoiced in time.`;
    case "invoice_differs":
      return `${plural(n, "invoice differs", "invoices differ")} from the care that was delivered.`;
    case "stock_late":
      return `${plural(n, "stock difference is", "stock differences are")} past the time to explain.`;
    case "expense_waits":
      return `${plural(n, "expense waits", "expenses wait")} for a decision.`;
    case "stock_correction_waits":
      return `${plural(n, "stock correction waits", "stock corrections wait")} for a decision.`;
    case "scans_low": {
      const before =
        action.percent_before == null
          ? ""
          : `, after ${percent(Number(action.percent_before))} the week before`;
      return `Only ${percent(Number(action.percent))} of sessions had each dialyzer scanned last week${before}. ${plural(n, "session needs", "sessions need")} a look.`;
    }
    case "handover_late":
      return `${plural(n, "handover task is", "handover tasks are")} past due.`;
  }
}

/** The last full week in a few sentences, each from the figures shown below. */
export function inShort(network: Network): string[] {
  const n = lastIndex(network.weeks, (week) => week.complete);
  const last = network.total.weeks[n];
  const before = network.total.weeks[n - 1];
  if (!last?.centres) return ["No centre has a booking in the last full week."];
  const lines = [
    `${whole(last.delivered)} of ${whole(last.booked)} booked sessions were delivered at ${plural(last.centres, "centre", "centres")}. In ${whole(last.missed)}, the patient did not come.`,
  ];
  const scans = share(last.scanned, last.delivered);
  if (scans !== null) {
    const old = before ? share(before.scanned, before.delivered) : null;
    const change = old === null ? 0 : scans - old;
    lines.push(
      `Each dialyzer was scanned in ${percent(scans)} of delivered sessions${old === null ? "" : Math.abs(change) < 0.05 ? ", as in the week before" : `, ${tenth(Math.abs(change))} points ${change > 0 ? "more" : "less"} than the week before`}. The target is more than ${network.scan_target}%.`,
    );
  }
  let worst = { name: "", fall: 0 };
  for (const centre of network.centres) {
    const [now, then] = [centre.trend.weeks[n], centre.trend.weeks[n - 1]].map(
      (one) => (one ? share(one.scanned, one.delivered) : null),
    );
    if (now != null && then != null && then - now > worst.fall)
      worst = { name: centre.name, fall: then - now };
  }
  if (worst.fall >= 1)
    lines.push(
      `Scans fell most at ${worst.name}, by ${tenth(worst.fall)} points.`,
    );
  for (const cash of last.money)
    if (cash.late_minor || cash.under_minor)
      lines.push(
        `Of ${money(cash.expected_minor, cash.currency)} of care, ${money(cash.late_minor, cash.currency)} is not invoiced in time and ${money(cash.under_minor, cash.currency)} is invoiced too little.`,
      );
  return lines;
}
