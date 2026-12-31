// The page for the finance lead: what care is worth, and what of it nobody asked for.
import type { LateMoney, MoneyFigures } from "../generated/client.ts";
import { everyone, measures, money, partly, type Measure } from "./figures.js";
import {
  lastFull,
  library,
  type Both,
  type Kpi,
  type Place,
} from "./library.js";
import {
  drawActions,
  drawCompare,
  missingCard,
  mountPage,
  pickOne,
  pickPeriod,
  tag,
  trendCard,
  type Card,
  type PageOperations,
} from "./page.js";
import { drawRows, drawTable, title, type Row } from "./panels.js";

const AMOUNTS = [
  "expected_minor",
  "invoiced_minor",
  "late_minor",
  "under_minor",
  "over_minor",
  "expenses_minor",
];
const kpis = (both: Both | null): Kpi[] =>
  library(both?.currency ?? null).filter(
    (one) => one.area === "money" && one.parts,
  );
const whole = (value: number): string => value.toLocaleString();
const part = (value: number, all: number): string =>
  all
    ? `${((100 * value) / all).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`
    : "";

/** The rows about money, and the electricity for each session. */
export const moneyRows = (both: Both): Measure[] =>
  measures(both.network).filter(
    (one) =>
      AMOUNTS.includes(one.code.split("/")[0]!) ||
      /^power\/.*\/session$/.test(one.code),
  );

/** The last full month in a few sentences, each currency on its own. */
export function financeInShort(both: Both): string[] {
  const n = lastFull(both, "months");
  const period = both.network.months[n];
  const total = both.network.total.months[n];
  if (!period || !total?.money.length)
    return ["No care with an agreed rate is recorded in the last full month."];
  return [
    ...total.money.map(
      (one) =>
        `Care of ${title("months", period)} is worth ${money(one.expected_minor, one.currency)} at the agreed rates. ${money(one.late_minor, one.currency)} (${part(one.late_minor, one.expected_minor)}) is not invoiced in time, and ${money(one.under_minor, one.currency)} is invoiced too little.`,
    ),
    "This is no profit. Pay, rent and payments that arrived are not recorded.",
  ];
}

const compareCard: Card = {
  name: "compare",
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(el("h2", undefined, "Centres side by side"));
    const { field, now } = pickPeriod(page, both);
    const rows = moneyRows(both);
    if (!now || !rows.length) {
      card.appendChild(
        el(
          "p",
          undefined,
          partly(page.missing, "No invoice or rate is recorded."),
        ),
      );
      return;
    }
    const note = el("p");
    note.appendChild(tag(page.work, "counted"));
    card.appendChild(note);
    card.appendChild(field);
    const without = both.places.map(
      (one) => one[now.which][now.n]?.money?.without_price ?? null,
    );
    drawTable(
      page.work,
      card,
      "Amounts",
      ["Amount", everyone(page.missing), ...both.places.map((one) => one.name)],
      [
        ...rows.map((measure): Row => {
          const values = [
            both.network.total[now.which][now.n],
            ...both.places.map((one) => one[now.which][now.n]?.figures),
          ].map((one) => (one ? measure.value(one) : null));
          return {
            code: measure.code,
            label: measure.label,
            cells: values.map((value) => ({
              text: value === null ? null : measure.show(value),
            })),
          };
        }),
        {
          code: "without_price",
          label: "Sessions without an agreed rate or a scan",
          cells: [
            without.reduce<number>((sum, one) => sum + (one ?? 0), 0),
            ...without,
          ].map((one) => ({ text: one === null ? null : whole(one) })),
        },
      ],
    );
    if (both.currency) {
      card.appendChild(el("h3", undefined, "As a part of the value"));
      drawCompare(card, both, page, "Shares", kpis(both), now.which, now.n);
    }
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "▼ marks the centre that is furthest behind the others. Invoices for newer care may not be due yet. Too little and too much are never set off against each other.",
      ),
    );
  },
};

const AGES: [LateMoney["days"], string][] = [
  ["to_7", "Up to 7 days late"],
  ["to_30", "8 to 30 days late"],
  ["over_30", "More than 30 days late"],
];
const lateOf = (places: Place[], days: LateMoney["days"], currency: string) =>
  places
    .flatMap((one) => one.money?.late ?? [])
    .filter((one) => one.days === days && one.currency === currency)
    .reduce(
      (sum, one) => ({
        amount: sum.amount + one.amount_minor,
        sessions: sum.sessions + one.sessions,
      }),
      { amount: 0, sessions: 0 },
    );
const lateCard: Card = {
  name: "late",
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(
      el("h2", undefined, "Not invoiced today, by how late it is"),
    );
    const currencies = [
      ...new Set(
        both.places.flatMap((one) =>
          (one.money?.late ?? []).map((late) => late.currency),
        ),
      ),
    ].sort();
    if (!currencies.length) {
      card.appendChild(
        el("p", undefined, partly(page.missing, "No invoice is late.")),
      );
      return;
    }
    for (const currency of currencies)
      drawTable(
        page.work,
        card,
        `Late invoices, ${currency}`,
        [
          "Since the due day",
          everyone(page.missing),
          ...both.places.map((one) => one.name),
        ],
        AGES.map(([days, label]) => ({
          code: `${days}/${currency}`,
          label,
          cells: [both.places, ...both.places.map((one) => [one])].map(
            (places) => {
              const { amount, sessions } = lateOf(places, days, currency);
              return {
                text: sessions
                  ? `${money(amount, currency)} · ${whole(sessions)}`
                  : "0",
              };
            },
          ),
        })),
      );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "The value at agreed rates, and the number of sessions. Start with the oldest, because a payer can refuse a late invoice.",
      ),
    );
  },
};

/** The same payer at several centres makes one row. */
export function byPayer(list: (MoneyFigures | null | undefined)[]) {
  const found = new Map<string, MoneyFigures["payers"][number]>();
  for (const one of list.flatMap((figures) => figures?.payers ?? [])) {
    const key = `${one.payer}/${one.currency}`;
    const sum = found.get(key);
    if (!sum) found.set(key, { ...one });
    else
      for (const name of [
        "sessions",
        "expected_minor",
        "late_minor",
        "under_minor",
        "over_minor",
      ] as const)
        sum[name] += one[name];
  }
  return [...found.values()].sort(
    (a, b) => b.expected_minor - a.expected_minor,
  );
}

const REASONS: Record<MoneyFigures["reasons"][number]["reason"], string> = {
  not_delivered: "Invoiced, but the session did not take place",
  not_finished: "The session is not finished",
  multiple_invoices: "More than one invoice",
  invoice_ownership: "New, used or own dialyzer does not match the scan",
  invoice_code: "Another service was invoiced",
  invoice_date: "Another date",
  invoice_amount: "Another amount than the agreed rate",
  invoice_currency: "Another currency",
  missing_scan: "No dialyzer was scanned",
  missing_terms: "No terms are agreed",
  missing_rate: "No rate is agreed",
  missing_invoice_ownership: "The invoice does not name the dialyzer",
  missing_amount: "The invoice has no amount",
  missing_currency: "The invoice has no currency",
};
const payersCard: Card = {
  name: "payers",
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(el("h2", undefined, "Who pays, and why invoices differ"));
    const { field, now } = pickPeriod(page, both, "when");
    if (!now) {
      card.appendChild(
        el(
          "p",
          undefined,
          partly(page.missing, "No centre has a booking yet."),
        ),
      );
      return;
    }
    const [where, place] = pickOne(page, "Centre", "where", [
      ["", everyone(page.missing)],
      ...both.places.map((one): [string, string] => [one.id, one.name]),
    ]);
    const row = el("div", "dc-work-row");
    row.appendChild(field);
    row.appendChild(where);
    card.appendChild(row);
    if (place) page.missing = 0;
    const list = both.places
      .filter((one) => !place || one.id === place)
      .map((one) => one[now.which][now.n]?.money);
    const payers = byPayer(list);
    if (payers.length)
      drawTable(
        page.work,
        card,
        "Payers",
        [
          "Payer",
          "Sessions",
          "Value of the care",
          "For each session",
          "Not invoiced in time",
          "Too little",
          "Too much",
        ],
        payers.map((one) => ({
          code: `${one.payer}/${one.currency}`,
          label: one.payer,
          cells: [
            whole(one.sessions),
            ...[
              one.expected_minor,
              one.expected_minor / one.sessions,
              one.late_minor,
              one.under_minor,
              one.over_minor,
            ].map((amount) => money(amount, one.currency)),
          ].map((text) => ({ text })),
        })),
      );
    else
      card.appendChild(
        el(
          "p",
          undefined,
          partly(page.missing, "No session has an agreed rate in this period."),
        ),
      );
    card.appendChild(el("h3", undefined, "Why invoices differ"));
    const reasons = new Map<keyof typeof REASONS, number>();
    for (const one of list.flatMap((figures) => figures?.reasons ?? []))
      reasons.set(one.reason, (reasons.get(one.reason) ?? 0) + one.count);
    const sorted = [...reasons].sort((a, b) => b[1] - a[1]);
    if (sorted.length)
      drawRows(
        page.work,
        card,
        sorted.map(([code, value]) => ({
          code,
          label: REASONS[code],
          value,
          text: whole(value),
        })),
        sorted[0]![1],
      );
    else
      card.appendChild(
        el("p", undefined, partly(page.missing, "No invoice differs.")),
      );
    card.appendChild(
      el("p", "dc-work-small", "One invoice can differ for several reasons."),
    );
  },
};

const waitsCard: Card = {
  name: "waits",
  draw: (card, both, page) => {
    card.appendChild(
      page.work.el("h2", undefined, "What waits for somebody, about money"),
    );
    drawActions(
      page,
      card,
      both,
      both.network.actions.filter((one) => one.priority === "money"),
    );
  },
};

const changedCard: Card = {
  name: "trend",
  draw: (card, both, page) => {
    if (both.currency) trendCard(kpis(both)).draw(card, both, page);
    else {
      card.appendChild(page.work.el("h2", undefined, "How it changed"));
      card.appendChild(
        page.work.el(
          "p",
          undefined,
          "The centres use no currency or several, so there is no one chart.",
        ),
      );
    }
  },
};

export function mountFinance(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(root, operations, "Finance", financeInShort, [
    compareCard,
    lateCard,
    payersCard,
    changedCard,
    waitsCard,
    missingCard(["money"]),
  ]);
}
