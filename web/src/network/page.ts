import type {
  Action,
  CauseCount,
  LotSearch,
  Network,
  NetworkCare,
  NetworkMoney,
  NetworkSupply,
} from "../generated/client.ts";
import { refusal } from "../shell/words.js";
import { createWork } from "../shell/work.js";
import { everyone, money, partly, toDo, type Span } from "./figures.js";
import {
  AREAS,
  combine,
  figure,
  lastFull,
  library,
  placeId,
  shown,
  STATES,
  together,
  type Both,
  type Kpi,
} from "./library.js";
import {
  drawTable,
  drawTrends,
  monthName,
  STYLES,
  title,
  type Work,
} from "./panels.js";

export type PageOperations = {
  read: () => Promise<Network>;
  care: () => Promise<NetworkCare>;
  supply: () => Promise<NetworkSupply>;
  // For the pages that show payers and lots.
  money?: (() => Promise<NetworkMoney>) | undefined;
  lot?: ((code: string) => Promise<LotSearch>) | undefined;
  // Opens another page of the head office. False if there is none.
  open?: ((label: string) => boolean) | undefined;
};

export type Page = {
  work: Work;
  render: () => void;
  // The choices of this page. They survive a refresh.
  picked: Map<string, string>;
  // Centres that are not counted, because their figures are not ready. A card that is
  // only about one centre sets it to 0.
  missing: number;
  open: (label: string) => void;
  lot: PageOperations["lot"];
};
type Card = {
  name: string;
  // It asks the centres itself, so it does not depend on the figures.
  live?: boolean;
  // Somebody asked for the newest figures.
  refresh?: (page: Page) => void;
  draw: (card: HTMLElement, both: Both, page: Page) => void;
};

/** Whether there is anything to say, and all of it is about the same centres. */
const readable = (both: Both): boolean =>
  !both.uneven && !(both.missing && !both.places.length);

/** One page of the head office: a heading, then its cards. It changes nothing. */
export function mountPage(
  root: HTMLElement,
  operations: PageOperations,
  heading: string,
  intro: (both: Both) => string[],
  cards: Card[],
): () => void {
  let both: Both | null = null;
  let trouble: string | null = null;
  let latest = 0;
  const picked = new Map<string, string>();
  const work = createWork(root, { render, look, refusals: {}, me: "" });
  const { el, mark, button, part } = work;
  const page: Page = {
    work,
    render,
    picked,
    missing: 0,
    open: (label) => void operations.open?.(label),
    lot: operations.lot,
  };
  work.view.className += " dc-net";
  work.view.appendChild(el("style", undefined, STYLES));
  for (const { name } of [{ name: "top" }, ...cards])
    work.add(name, "dc-work-card");

  const ask = async (): Promise<Both> =>
    combine(
      ...(await Promise.all([
        operations.read(),
        operations.care(),
        operations.supply(),
        operations.money?.(),
      ])),
    );
  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      let found = await ask();
      // A centre can become ready between two of the answers. Then they fit next time.
      if (found.uneven) found = await ask();
      if (work.closed() || mine !== latest) return;
      both = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This page may be out of date.";
    }
    render();
  }

  function render(): void {
    part("top", [both?.as_of, both?.freshness, trouble], (card) => {
      card.appendChild(el("h2", undefined, heading));
      if (trouble) {
        const node = el("p", "dc-work-note dc-work-bad", trouble);
        node.setAttribute("role", "alert");
        card.appendChild(node);
      }
      if (both) {
        const none = !both.places.length && both.missing;
        if (both.uneven || none) {
          const why = none
            ? "No figures are ready yet. Refresh this page in a few minutes."
            : "The figures of some centres are just being renewed. Refresh this page in a minute.";
          const node = el("p", "dc-work-note", why);
          node.setAttribute("role", "status");
          card.appendChild(node);
        }
        for (const line of readable(both) ? intro(both) : []) {
          const node = el("p", undefined, partly(both.missing, line));
          mark(node, "short");
          card.appendChild(node);
        }
        card.appendChild(
          el(
            "p",
            "dc-work-small",
            `As of ${new Date(Math.min(...both.as_of.map(Date.parse))).toLocaleString()}. Only sums are shown here, and no patient.`,
          ),
        );
        for (const line of both.freshness)
          card.appendChild(el("p", "dc-work-small", line));
      } else if (!trouble) card.appendChild(el("p", undefined, "Loading."));
      card.appendChild(
        button("Refresh", "refresh", "true", () => {
          for (const one of cards) one.refresh?.(page);
          void look();
        }),
      );
    });
    const found = both;
    if (!found) return;
    for (const { name, draw, live } of cards)
      part(name, [found.as_of, found.freshness, [...picked]], (card) => {
        const shows = live || readable(found);
        card.className = shows ? "dc-work-card" : "";
        if (!shows) return;
        page.missing = live ? 0 : found.missing;
        draw(card, found, page);
        if (page.missing)
          card.appendChild(
            el(
              "p",
              "dc-work-small",
              `${page.missing === 1 ? "1 centre is" : `${page.missing} centres are`} not counted here, because the figures are not ready.`,
            ),
          );
      });
  }

  render();
  void look();
  return work.close;
}

/** Keeps a choice on the page and draws again. */
export function pickOne(
  { work, picked, render }: Page,
  label: string,
  name: string,
  options: [string, string][],
  fallback = options[0]?.[0] ?? "",
): [HTMLElement, string] {
  const kept = picked.get(name);
  const value = options.some(([code]) => code === kept) ? kept! : fallback;
  const field = work.choice(label, name, value, options, (next) => {
    picked.set(name, next);
    render();
  });
  return [field, value];
}

export function tag({ el }: Work, state: Kpi["state"]): HTMLElement {
  const look = state === "partly" ? "none" : state;
  return el("span", `dc-net-tag dc-net-${look}`, STATES[state]);
}

/** Weeks and months with a booking, the newest first. */
export function periodsOf(both: Both, spans: Span[]) {
  return spans.flatMap((which) =>
    both.network[which]
      .map((period, n) => ({ which, n, period }))
      .filter(({ n }) => both.network.total[which][n]?.centres)
      .reverse()
      .map((one) => ({
        ...one,
        code: `${one.which}/${one.period.start}`,
        label: `${one.which === "weeks" ? "Week" : "Month"}: ${title(one.which, one.period)}`,
      })),
  );
}
export function pickPeriod(page: Page, both: Both, name = "period") {
  const periods = periodsOf(both, ["weeks", "months"]);
  const first = periods.find((one) => one.period.complete) ?? periods[0];
  const [field, code] = pickOne(
    page,
    "Period",
    name,
    periods.map((one) => [one.code, one.label]),
    first?.code,
  );
  return { field, now: periods.find((one) => one.code === code) };
}

/** The places of the worst figure, or of the best. Empty if all are the same. */
export function behind(
  kpi: Kpi,
  values: (number | null)[],
  end: "last" | "first" = "last",
): number[] {
  const known = values.filter((one): one is number => one !== null);
  const [low, high] = [Math.min(...known), Math.max(...known)];
  if (!kpi.better || known.length < 2 || low === high) return [];
  const wanted = (kpi.better === "more") === (end === "last") ? low : high;
  return values.flatMap((one, n) => (one === wanted ? [n] : []));
}
export const namesOf = (both: Both, at: number[]): string =>
  at.length > 2
    ? `${at.length} centres`
    : listed(at.map((n) => both.places[n]!.name));

export function drawCompare(
  card: HTMLElement,
  both: Both,
  page: Page,
  name: string,
  kpis: Kpi[],
  which: Span,
  n: number,
): void {
  drawTable(
    page.work,
    card,
    name,
    ["Measure", everyone(page.missing), ...both.places.map((one) => one.name)],
    kpis.map((kpi) => {
      const numbers = both.places.map((one) => one[which][n]);
      const values = numbers.map((one) => figure(kpi, [one]));
      const last = behind(kpi, values);
      return {
        code: kpi.code,
        label: kpi.name,
        cells: [
          { text: textOf(kpi, together(both, kpi, both.places, which, n)) },
          ...values.map((value, at) => ({
            text: textOf(kpi, value),
            low: last.includes(at),
          })),
        ],
      };
    }),
  );
}
const textOf = (kpi: Kpi, value: number | null): string | null =>
  value === null ? null : shown(kpi, value);

export const untyped = (both: Both): string[] => {
  const n = lastFull(both, "months");
  return both.places.filter((one) => !one.months[n]?.typed).map((o) => o.name);
};
export const listed = (names: string[]): string =>
  names.length < 2
    ? (names[0] ?? "")
    : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

export const CAUSES: Record<CauseCount["cause"], string> = {
  travel: "Travel or transport",
  unwell: "Felt unwell at home",
  hospital: "In hospital",
  cost: "Cost or papers",
  family_or_work: "Family or work",
  low_pressure: "Low blood pressure",
  access: "Problem with the access",
  clotted: "Clotting",
  machine: "Machine or power",
  water: "Water",
  staff: "Staff",
  asked: "Patient asked to stop",
  did_not_come: "Did not come, no reason known",
  other: "Another reason",
};

/** Everything of this list that waits, each with who has to act. */
export function drawActions(
  { work, missing }: Page,
  card: HTMLElement,
  both: Both,
  actions: Action[],
): void {
  const { el, mark } = work;
  if (!actions.length) {
    card.appendChild(
      el("p", undefined, partly(missing, "Nothing waits for anybody.")),
    );
    return;
  }
  const list = el("ol", "dc-net-tasks");
  actions.forEach((action, n) => {
    const item = el("li", "dc-net-task");
    mark(item, "waits", action.kind);
    item.appendChild(el("span", "dc-net-rank", `${n + 1}.`));
    const body = el("div");
    const place = both.places.find((one) => one.id === placeId(action));
    const head = el("p");
    head.appendChild(el("strong", undefined, place?.name ?? action.site_id));
    head.appendChild(el("span", undefined, ` · ${toDo(action)}`));
    body.appendChild(head);
    body.appendChild(
      el(
        "p",
        "dc-work-small",
        [
          ...action.amounts.map((one) => money(one.amount_minor, one.currency)),
          action.owners.length
            ? `${action.owner_by === "task" ? "Owner" : "To act"}: ${action.owners.join(", ")}`
            : "Nobody there has the role to act",
        ].join(" · "),
      ),
    );
    item.appendChild(body);
    list.appendChild(item);
  });
  card.appendChild(list);
}

/** What a centre typed is shown apart from what was counted. */
export function typedCard(kpis: Kpi[]): Card {
  return {
    name: "typed",
    draw: (card, both, page) => {
      const { el } = page.work;
      card.appendChild(
        el("h2", undefined, "Typed by the centres once a month"),
      );
      const note = el("p");
      note.appendChild(tag(page.work, "typed"));
      note.appendChild(
        el(
          "span",
          "dc-work-small",
          ` The managers type these totals. They are not counted from sessions.${both.care.definitions === "approved" ? "" : " A clinician still has to approve what each one means, so do not judge a centre by them yet."}`,
        ),
      );
      card.appendChild(note);
      const months = both.network.months
        .map((period, n) => ({ period, n }))
        .filter(
          ({ period, n }) =>
            period.complete && both.places.some((one) => one.months[n]?.typed),
        )
        .reverse();
      if (!months.length) {
        card.appendChild(
          el(
            "p",
            undefined,
            partly(
              page.missing,
              "No centre has typed the totals of a month yet.",
            ),
          ),
        );
        return;
      }
      const [field, start] = pickOne(
        page,
        "Month",
        "month",
        months.map(({ period }) => [period.start, monthName(period.start)]),
      );
      card.appendChild(field);
      const n = months.find(({ period }) => period.start === start)!.n;
      drawCompare(card, both, page, "Typed totals", kpis, "months", n);
      const without = both.places
        .filter((one) => !one.months[n]?.typed)
        .map((one) => one.name);
      card.appendChild(
        el(
          "p",
          "dc-work-small",
          `${without.length ? `Nothing typed yet by ${listed(without)}. ` : ""}▼ marks the centre that is furthest behind the others. One case can move a small centre a lot.`,
        ),
      );
    },
  };
}

export function countedCard(kpis: Kpi[]): Card {
  return {
    name: "compare",
    draw: (card, both, page) => {
      const { el } = page.work;
      card.appendChild(el("h2", undefined, "Centres side by side"));
      const { field, now } = pickPeriod(page, both);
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
      const note = el("p");
      note.appendChild(tag(page.work, "counted"));
      card.appendChild(note);
      card.appendChild(field);
      drawCompare(card, both, page, "Counted figures", kpis, now.which, now.n);
      card.appendChild(
        el(
          "p",
          "dc-work-small",
          "▼ marks the centre that is furthest behind the others. Unknown means that there was nothing to count.",
        ),
      );
    },
  };
}

export function trendCard(kpis: Kpi[]): Card {
  return {
    name: "trend",
    draw: (card, both, page) => {
      const { el } = page.work;
      card.appendChild(el("h2", undefined, "How it changed"));
      const row = el("div", "dc-work-row");
      const [measure, code] = pickOne(
        page,
        "Measure",
        "measure",
        kpis.map((one) => [one.code, one.name]),
      );
      const kpi = kpis.find((one) => one.code === code)!;
      const spans: [string, string][] =
        kpi.state === "typed"
          ? [["months", "Month"]]
          : [
              ["weeks", "Week"],
              ["months", "Month"],
            ];
      const [by, span] = pickOne(page, "By", "span", spans);
      row.appendChild(measure);
      row.appendChild(by);
      card.appendChild(row);
      const which = span as Span;
      const typed = kpi.state === "typed";
      // Not before the first figure anywhere, and no running month without a form.
      const from = both.network[which].findIndex((_, n) =>
        typed
          ? both.places.some((one) => one[which][n]?.typed)
          : both.network.total[which][n]?.centres,
      );
      const upTo = typed ? lastFull(both, which) + 1 : undefined;
      const cut = <T>(list: T[]): T[] => list.slice(Math.max(0, from), upTo);
      drawTrends(page.work, card, {
        label: kpi.name,
        which,
        periods: cut(both.network[which]),
        series: both.places.map((one) => ({
          name: one.name,
          values: cut(one[which]).map((numbers) => figure(kpi, [numbers])),
        })),
        show: (value) => shown(kpi, value),
        top: kpi.top,
      });
      card.appendChild(
        el(
          "p",
          "dc-work-small",
          `${typed ? "" : `The light bar is the ${which === "weeks" ? "week" : "month"} that still runs. `}A gap means unknown.`,
        ),
      );
    },
  };
}

export function missingCard(areas: Kpi["area"][]): Card {
  return {
    name: "missing",
    draw: (card, _, page) => {
      const { el, mark } = page.work;
      card.appendChild(el("h2", undefined, "Not measured yet"));
      const list = el("ul", "dc-work-list");
      for (const kpi of library(null)) {
        if (!kpi.gap || !areas.includes(kpi.area)) continue;
        const item = el("li", "dc-work-item");
        mark(item, "missing", kpi.code);
        item.appendChild(el("strong", undefined, kpi.name));
        item.appendChild(el("p", undefined, kpi.gap.why));
        item.appendChild(
          el("p", "dc-work-small", `First step: ${kpi.gap.first}`),
        );
        list.appendChild(item);
      }
      card.appendChild(list);
    },
  };
}
export const inAreas = (
  areas: Kpi["area"][],
  state: Kpi["state"],
  currency: string | null = null,
): Kpi[] =>
  library(currency).filter(
    (one) => areas.includes(one.area) && one.state === state,
  );
export { AREAS };
export type { Card };
