// Four pages of the head office: what is measured, what is missing, how it compares
// with published figures, and the view for the chief executive.
import {
  everyone,
  inShort,
  lastIndex,
  measures,
  partly,
  toDo,
} from "./figures.js";
import {
  AREAS,
  figure,
  lastFull,
  latest,
  latestOfAll,
  together,
  library,
  shown,
  spanOf,
  STATES,
  type Both,
  type Kpi,
} from "./library.js";
import {
  behind,
  listed,
  mountPage,
  namesOf,
  pickOne,
  tag,
  untyped,
  type Card,
  type Page,
  type PageOperations,
} from "./page.js";
import { drawTable, monthName, title } from "./panels.js";
import { REFERENCES, type Reference } from "./references.js";

const many = (count: number, one: string, more: string): string =>
  `${count} ${count === 1 ? one : more}`;
const inState = (state: Kpi["state"]): number =>
  library(null).filter((one) => one.state === state).length;
const when = (kpi: Kpi): string =>
  spanOf(kpi) === "weeks" ? "last full week" : "last full month";

function link({ work }: Page, text: string, href: string): HTMLElement {
  const node = work.el("a", undefined, text);
  node.setAttribute("href", href);
  node.setAttribute("target", "_blank");
  node.setAttribute("rel", "noreferrer noopener");
  return node;
}

// The library.

const libraryCard: Card = {
  name: "library",
  draw: (card, both, page) => {
    const { el, mark } = page.work;
    const all = library(both.currency);
    card.appendChild(el("h2", undefined, "Every measure"));
    const row = el("div", "dc-work-row");
    const [areas, area] = pickOne(page, "Area", "area", [
      ["", "All areas"],
      ...Object.entries(AREAS),
    ]);
    const [states, state] = pickOne(page, "State", "state", [
      ["", "All states"],
      ...Object.entries(STATES),
    ]);
    row.appendChild(areas);
    row.appendChild(states);
    card.appendChild(row);
    const found = all.filter(
      (one) => (!area || one.area === area) && (!state || one.state === state),
    );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        `${found.length} of ${all.length} measures. Open one to see how it is worked out.`,
      ),
    );
    for (const kpi of found) {
      const box = el("details");
      mark(box, "kpi", kpi.code);
      const head = el("summary");
      head.appendChild(el("strong", undefined, kpi.name));
      head.appendChild(el("span", undefined, " "));
      head.appendChild(tag(page.work, kpi.state));
      const value = kpi.parts ? latestOfAll(both, kpi) : null;
      if (kpi.parts)
        head.appendChild(
          el(
            "span",
            "dc-work-small",
            ` ${shown(kpi, value)} at ${page.missing ? "the centres that are ready" : "all centres"}, ${when(kpi)}`,
          ),
        );
      box.appendChild(head);
      const facts = el("dl");
      const add = (term: string, text: string | HTMLElement): void => {
        facts.appendChild(el("dt", undefined, term));
        const node = el("dd", undefined, typeof text === "string" ? text : "");
        if (typeof text !== "string") node.appendChild(text);
        facts.appendChild(node);
      };
      add("What it says", kpi.what);
      add("How it is worked out", kpi.formula);
      add("Where it comes from", kpi.from);
      if (kpi.page) add("Where to see it", `${kpi.page}, as of today`);
      add("Who should answer for it", kpi.owner);
      add("How often to look", kpi.review);
      const reference = REFERENCES.find((one) => one.kpi === kpi.code);
      if (reference)
        add(
          "Published figure",
          link(
            page,
            `${reference.figure} (${reference.source})`,
            reference.link,
          ),
        );
      if (kpi.gap) add("First step", kpi.gap.first);
      box.appendChild(facts);
      card.appendChild(box);
    }
  },
};

export function mountLibrary(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(
    root,
    operations,
    "KPI library",
    () => [
      `Di-Care counts ${inState("counted")} measures from its own records, and the centres type ${inState("typed")} more once a month.`,
      `For ${inState("partly")}, the data is there but no figure is made yet. ${inState("none")} are not measured at all.`,
      "The definitions are a proposal. The people named as responsible have to approve them before real use.",
    ],
    [libraryCard],
  );
}

// Gaps.

const URGENCY = {
  1: "First: safety or the basis of other figures",
  2: "Next",
  3: "Later",
} as const;

/** The figure of each centre, but not a 0 that only stands for missing records. */
const certain = (both: Both, kpi: Kpi): (number | null)[] => {
  const which = spanOf(kpi);
  const n = lastFull(both, which);
  return latest(both, kpi).map((value, at) => {
    const own = both.places[at]?.[which][n];
    return value === 0 && kpi.sure && !(own && kpi.sure(own)) ? null : value;
  });
};
const FAILS = {
  least: (value: number, limit: number) => value < limit,
  most: (value: number, limit: number) => value > limit,
  under: (value: number, limit: number) => value >= limit,
};

/** The published values that a centre does not reach, in the last full period. */
export function missed(
  both: Both,
): { reference: Reference; kpi: Kpi; places: [string, number][] }[] {
  const all = library(both.currency);
  return REFERENCES.flatMap((reference) => {
    const kpi = all.find((one) => one.code === reference.kpi);
    const reach = reference.reach;
    if (!kpi || !reach) return [];
    const values = certain(both, kpi);
    const places = both.places.flatMap((one, n): [string, number][] => {
      const value = values[n];
      return value != null && FAILS[reach.side](value, reach.value)
        ? [[one.name, value]]
        : [];
    });
    return places.length ? [{ reference, kpi, places }] : [];
  });
}

/** Where one centre is furthest from all centres together, in points of 100. */
export function apart(both: Both, most: number) {
  return library(both.currency)
    .flatMap((kpi) => {
      if (kpi.scale !== 100 || !kpi.better) return [];
      const values = latest(both, kpi);
      const all = latestOfAll(both, kpi);
      const at = behind(kpi, values);
      return !at.length || all === null
        ? []
        : [
            {
              kpi,
              all,
              place: namesOf(both, at),
              value: values[at[0]!]!,
              points: Math.abs(values[at[0]!]! - all),
            },
          ];
    })
    .sort((a, b) => b.points - a.points)
    .slice(0, most);
}

const countsCard: Card = {
  name: "counts",
  draw: (card, _, page) => {
    const { el, mark } = page.work;
    card.appendChild(el("h2", undefined, "How much we can know today"));
    const tiles = el("div", "dc-net-tiles");
    for (const state of Object.keys(STATES) as Kpi["state"][]) {
      const tile = el("div", "dc-net-tile");
      mark(tile, "state", state);
      tile.appendChild(el("p", "dc-net-big", String(inState(state))));
      tile.appendChild(tag(page.work, state));
      tiles.appendChild(tile);
    }
    card.appendChild(tiles);
  },
};

const registerCard: Card = {
  name: "register",
  draw: (card, _, page) => {
    const { el, mark } = page.work;
    card.appendChild(
      el("h2", undefined, "What we can't measure, and what to do first"),
    );
    const [field, urgency] = pickOne(page, "Show", "urgency", [
      ["", "Everything"],
      ...Object.entries(URGENCY),
    ]);
    card.appendChild(field);
    const gaps = library(null)
      .filter(
        (one) => one.gap && (!urgency || `${one.gap.urgency}` === urgency),
      )
      .sort((a, b) => a.gap!.urgency - b.gap!.urgency);
    const list = el("ol", "dc-net-tasks");
    gaps.forEach((kpi, n) => {
      const item = el("li", "dc-net-task");
      mark(item, "gap", kpi.code);
      item.appendChild(el("span", "dc-net-rank", `${n + 1}.`));
      const body = el("div");
      const head = el("p");
      head.appendChild(el("strong", undefined, kpi.name));
      head.appendChild(el("span", undefined, " "));
      head.appendChild(tag(page.work, kpi.state));
      body.appendChild(head);
      body.appendChild(el("p", undefined, kpi.gap!.why));
      body.appendChild(el("p", undefined, `First step: ${kpi.gap!.first}`));
      body.appendChild(
        el(
          "p",
          "dc-work-small",
          `${URGENCY[kpi.gap!.urgency].split(":")[0]} · Today: ${kpi.from}. · Needs an owner. Suggested: ${kpi.owner}`,
        ),
      );
      item.appendChild(body);
      list.appendChild(item);
    });
    card.appendChild(list);
  },
};

/** Where nobody knows whether a published figure is reached. */
export function unknownReach(both: Both): { kpi: Kpi; places: string[] }[] {
  const all = library(both.currency);
  return REFERENCES.flatMap((reference) => {
    const kpi = all.find((one) => one.code === reference.kpi);
    if (!kpi || !reference.reach) return [];
    const values = certain(both, kpi);
    const places = both.places
      .filter((_, n) => values[n] == null)
      .map((one) => one.name);
    return places.length ? [{ kpi, places }] : [];
  });
}

const performanceCard: Card = {
  name: "performance",
  draw: (card, both, page) => {
    const { el, mark } = page.work;
    card.appendChild(el("h2", undefined, "Where centres fall short"));
    card.appendChild(el("h3", undefined, "Against a published figure"));
    const list = el("ul", "dc-work-list");
    const short = missed(both);
    const unknown = unknownReach(both);
    for (const { reference, kpi, places } of short) {
      const item = el("li", "dc-work-item");
      mark(item, "missed", reference.code);
      item.appendChild(el("strong", undefined, kpi.name));
      item.appendChild(
        el(
          "p",
          undefined,
          places
            .map(([name, value]) => `${name} ${shown(kpi, value)}`)
            .join(", "),
        ),
      );
      item.appendChild(
        el(
          "p",
          "dc-work-small",
          `Published: ${reference.figure}. ${reference.kind}. ${when(kpi)[0]!.toUpperCase()}${when(kpi).slice(1)}.`,
        ),
      );
      list.appendChild(item);
    }
    if (!short.length)
      list.appendChild(
        el(
          "li",
          undefined,
          partly(
            page.missing,
            unknown.length
              ? "No figure that is known falls short."
              : "Every centre reaches them.",
          ),
        ),
      );
    card.appendChild(list);
    for (const { kpi, places } of unknown) {
      const line = `${kpi.name}: unknown at ${listed(places)}.`;
      const node = el("p", "dc-work-small", line);
      mark(node, "unknown", kpi.code);
      card.appendChild(node);
    }
    card.appendChild(el("h3", undefined, "Furthest from the other centres"));
    drawTable(
      page.work,
      card,
      "Furthest from the other centres",
      ["Measure", "Centre", "There", everyone(page.missing), "Points apart"],
      apart(both, 6).map(({ kpi, place, value, all, points }) => ({
        code: kpi.code,
        label: kpi.name,
        cells: [
          { text: place },
          { text: shown(kpi, value) },
          { text: shown(kpi, all) },
          {
            text: points.toLocaleString(undefined, {
              maximumFractionDigits: 1,
            }),
          },
        ],
      })),
    );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "From the last full week, or the last full month where a week says too little. A small centre moves more from week to week.",
      ),
    );
  },
};

const ORDER = [
  [
    "Approve the definitions",
    "The medical director, nursing, finance and operations sign what each figure means.",
  ],
  [
    "Name one owner for each measure",
    "The list below suggests a role. A person has to accept it.",
  ],
  [
    "Get every centre to record the same way",
    "Compare centres only once their shifts, water checks and monthly totals are complete.",
  ],
  [
    "Then set targets",
    "Start from what our own centres reach, with the published figures beside it.",
  ],
] as const;
const orderCard: Card = {
  name: "order",
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(el("h2", undefined, "In this order"));
    const list = el("ol", "dc-net-tasks");
    ORDER.forEach(([name, text], n) => {
      const item = el("li", "dc-net-task");
      item.appendChild(el("span", "dc-net-rank", `${n + 1}.`));
      const body = el("div");
      body.appendChild(el("strong", undefined, name));
      const late = n === 2 ? untyped(both) : [];
      body.appendChild(
        el(
          "p",
          undefined,
          `${text}${late.length ? ` Last month is missing for ${listed(late)}.` : ""}`,
        ),
      );
      item.appendChild(body);
      list.appendChild(item);
    });
    card.appendChild(list);
  },
};

export function mountGaps(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(
    root,
    operations,
    "Strategy and gaps",
    (both) => {
      const short = missed(both);
      const urgent = library(null).filter((one) => one.gap?.urgency === 1);
      const late = untyped(both);
      return [
        `${many(inState("none") + inState("partly"), "measure has", "measures have")} no figure yet. ${urgent.length} of them should come first: ${listed(urgent.map((one) => one.name.toLowerCase()))}.`,
        short.length
          ? `At least one centre falls short of ${many(short.length, "published figure", "published figures")}.`
          : unknownReach(both).length
            ? "No figure that is known falls short of a published one, but some are unknown."
            : "Every centre reaches the published figures that we can compare.",
        ...(late.length
          ? [`${listed(late)} did not type the totals of last month.`]
          : []),
      ];
    },
    [countsCard, performanceCard, orderCard, registerCard],
  );
}

// Benchmarks.

const FITS = {
  same: "Same measure",
  close: "Close, not the same",
  context: "Only as context",
} as const;

const publishedCard: Card = {
  name: "published",
  draw: (card, both, page) => {
    const { el, mark } = page.work;
    const all = library(both.currency);
    card.appendChild(
      el("h2", undefined, "Published figures, with ours beside them"),
    );
    const [field, fit] = pickOne(page, "Show", "fit", [
      ["", "Everything"],
      ...Object.entries(FITS),
    ]);
    card.appendChild(field);
    for (const reference of REFERENCES) {
      if (fit && reference.fit !== fit) continue;
      const box = el("div", "dc-work-item");
      mark(box, "reference", reference.code);
      box.appendChild(el("h3", undefined, reference.what));
      const facts = el("dl");
      const add = (term: string, value: string | HTMLElement): void => {
        facts.appendChild(el("dt", undefined, term));
        const node = el(
          "dd",
          undefined,
          typeof value === "string" ? value : "",
        );
        if (typeof value !== "string") node.appendChild(value);
        facts.appendChild(node);
      };
      add(reference.kind, reference.figure);
      add("Source", link(page, reference.source, reference.link));
      const kpi = all.find((one) => one.code === reference.kpi);
      if (kpi) {
        const which = spanOf(kpi);
        add(
          `Ours, ${when(kpi)}`,
          `${kpi.name}: ${shown(kpi, latestOfAll(both, kpi))}`,
        );
        const n = lastFull(both, which);
        const short = missed(both).find(
          (one) => one.reference.code === reference.code,
        );
        add(
          "Each centre",
          both.places
            .map(
              (one) =>
                `${one.name} ${shown(kpi, figure(kpi, [one[which][n]]))}`,
            )
            .join(" · "),
        );
        if (reference.reach) {
          const values = certain(both, kpi);
          const known = values.filter((one) => one !== null).length;
          const without = both.places
            .filter((_, n) => values[n] == null)
            .map((one) => one.name);
          const rest = without.length ? ` · Unknown at ${listed(without)}` : "";
          add(
            "Result",
            !known
              ? partly(page.missing, "Unknown at every centre")
              : short
                ? `▼ ${listed(short.places.map(([name]) => name))} ${short.places.length === 1 ? "does" : "do"} not reach it${rest}`
                : `✓ Reached by all ${known} centres with a figure${rest}`,
          );
        }
      } else if (reference.code === "size") {
        const n = lastFull(both, "months");
        add(
          `Ours, ${monthName(both.network.months[n]!.start)}`,
          both.places
            .map(
              (one) =>
                `${one.name} ${(one.months[n]?.care.delivered ?? 0).toLocaleString()}`,
            )
            .join(" · "),
        );
      } else add("Ours", "Not measured yet");
      add(
        "Can it be compared?",
        `${FITS[reference.fit]}. ${reference.caution}`,
      );
      box.appendChild(facts);
      card.appendChild(box);
    }
  },
};

const ownCard: Card = {
  name: "own",
  draw: (card, both, page) => {
    const { el } = page.work;
    card.appendChild(
      el("h2", undefined, "Our own benchmark: the best of our centres"),
    );
    card.appendChild(
      el(
        "p",
        undefined,
        "The same definition at each centre makes this the fairest comparison that we have.",
      ),
    );
    const rows = library(both.currency).flatMap((kpi) => {
      if (!kpi.better || !kpi.parts) return [];
      const values = latest(both, kpi);
      const last = behind(kpi, values);
      if (!last.length) return [];
      const cell = (at: number[]) => ({
        text: `${shown(kpi, values[at[0]!]!)} · ${namesOf(both, at)}`,
      });
      return [
        {
          code: kpi.code,
          label: `${kpi.name}${kpi.state === "typed" ? " (typed)" : ""}`,
          cells: [
            { text: shown(kpi, latestOfAll(both, kpi)) },
            cell(behind(kpi, values, "first")),
            { ...cell(last), low: true },
          ],
        },
      ];
    });
    drawTable(
      page.work,
      card,
      "Our own benchmark",
      ["Measure", everyone(page.missing), "Best", "Furthest behind"],
      rows,
    );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "From the last full week, or the last full month where a week says too little. Measures that are the same everywhere are left out.",
      ),
    );
  },
};

export function mountBenchmarks(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(
    root,
    operations,
    "Benchmarks",
    () => [
      "We found no national figures that rank dialysis centres in India. These come from the government guideline, one model contract and single studies.",
      `Of ${REFERENCES.length} published figures, ${REFERENCES.filter((one) => one.fit === "same").length} measure the same as we do. The others are close, or only context.`,
    ],
    [ownCard, publishedCard],
  );
}

// The chief executive.

const SIGNALS: [code: string, page: string][] = [
  ["came", "Patients and journey"],
  ["four_hours", "Clinical and workforce"],
  ["water_days", "Clinical and workforce"],
  ["staffing", "Clinical and workforce"],
  ["infections", "Clinical and workforce"],
  ["late_value", "All centres"],
];
const DECISIONS = 5;

/** Such as "2.1 points more than the week before". */
export function change(both: Both, kpi: Kpi): string {
  const which = spanOf(kpi);
  const n = lastFull(both, which);
  const [was, is] = [latest(both, kpi, 1), latest(both, kpi)];
  // Only centres with both figures, or a missing form would look like a change.
  const same = both.places.filter((_, at) => was[at] != null && is[at] != null);
  const [then, now] = [n - 1, n].map((at) =>
    together(both, kpi, same, which, at),
  );
  const before = which === "weeks" ? "the week before" : "the month before";
  if (now == null || then == null) return "";
  const gap = Math.abs(now - then);
  const points = gap.toLocaleString(undefined, {
    maximumFractionDigits: kpi.scale === 1000 ? 2 : 1,
  });
  if (points === "0") return `As in ${before}`;
  return `${points}${kpi.scale === 100 ? " points" : ""} ${now > then ? "more" : "less"} than ${before}`;
}
const signals = (both: Both): [Kpi, string][] => {
  const all = library(both.currency);
  return SIGNALS.map(([code, page]) => [
    all.find((one) => one.code === code)!,
    page,
  ]);
};
const signalsCard: Card = {
  name: "signals",
  draw: (card, both, page) => {
    const { el, mark, button } = page.work;
    card.appendChild(
      el("h2", undefined, "Is care safe, reliable and paid for?"),
    );
    const tiles = el("div", "dc-net-tiles");
    for (const [kpi, target] of signals(both)) {
      const values = latest(both, kpi);
      const last = behind(kpi, values);
      const unknown = values.flatMap((one, n) => (one === null ? [n] : []));
      const tile = el("div", "dc-net-tile");
      mark(tile, "signal", kpi.code);
      tile.appendChild(el("p", undefined, kpi.name));
      tile.appendChild(
        el("p", "dc-net-big", shown(kpi, latestOfAll(both, kpi))),
      );
      const facts = [
        `${when(kpi)[0]!.toUpperCase()}${when(kpi).slice(1)}`,
        change(both, kpi),
        unknown.length ? `Without ${namesOf(both, unknown)}` : "",
      ].filter(Boolean);
      tile.appendChild(el("p", "dc-work-small", facts.join(". ")));
      if (last.length)
        tile.appendChild(
          el(
            "p",
            "dc-work-small",
            `▼ ${namesOf(both, last)}: ${shown(kpi, values[last[0]!]!)}`,
          ),
        );
      const foot = el("p");
      foot.appendChild(tag(page.work, kpi.state));
      tile.appendChild(foot);
      tile.appendChild(
        button("Look closer", "open", target, () => page.open(target)),
      );
      tiles.appendChild(tile);
    }
    card.appendChild(tiles);
  },
};

const decisionsCard: Card = {
  name: "decisions",
  draw: (card, both, page) => {
    const { el, mark, button } = page.work;
    const { actions, centres } = both.network;
    card.appendChild(el("h2", undefined, "What needs a decision this week"));
    // The first of each kind, so that one kind can't hide the others.
    const kinds = new Set<string>();
    const first = actions
      .filter((one) => !kinds.has(one.kind) && kinds.add(one.kind))
      .slice(0, DECISIONS);
    if (!first.length)
      card.appendChild(
        el("p", undefined, partly(page.missing, "Nothing waits for anybody.")),
      );
    const list = el("ol", "dc-net-tasks");
    first.forEach((action, n) => {
      const same = actions.filter((one) => one.kind === action.kind);
      const item = el("li", "dc-net-task");
      mark(item, "decision", action.kind);
      item.appendChild(el("span", "dc-net-rank", `${n + 1}.`));
      const body = el("div");
      const place = centres.find(
        (one) =>
          one.site_id === action.site_id && one.entity_id === action.entity_id,
      );
      const head = el("p");
      head.appendChild(el("strong", undefined, place?.name ?? action.site_id));
      head.appendChild(el("span", undefined, ` · ${toDo(action)}`));
      body.appendChild(head);
      body.appendChild(
        el(
          "p",
          "dc-work-small",
          [
            action.owners.length
              ? `${action.owner_by === "task" ? "Owner" : "To act"}: ${action.owners.join(", ")}`
              : "Nobody there has the role to act",
            ...(same.length > 1
              ? [
                  `Also at ${many(same.length - 1, "other centre", "other centres")}`,
                ]
              : []),
          ].join(" · "),
        ),
      );
      item.appendChild(body);
      list.appendChild(item);
    });
    card.appendChild(list);
    if (actions.length > first.length)
      card.appendChild(
        button(`See all ${actions.length}`, "open", "All centres", () =>
          page.open("All centres"),
        ),
      );
  },
};

const glanceCard: Card = {
  name: "glance",
  draw: (card, both, page) => {
    const { el } = page.work;
    const all = signals(both).map(([kpi]) => kpi);
    const values = all.map((kpi) => latest(both, kpi));
    const last = all.map((kpi, n) => behind(kpi, values[n]!));
    card.appendChild(el("h2", undefined, "Each centre at a glance"));
    drawTable(
      page.work,
      card,
      "Each centre at a glance",
      ["Centre", ...all.map((kpi) => kpi.name)],
      both.places.map((one, at) => ({
        code: one.name,
        label: one.name,
        cells: all.map((kpi, n) => ({
          text: values[n]![at] == null ? null : shown(kpi, values[n]![at]!),
          low: last[n]!.includes(at),
        })),
      })),
    );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "▼ marks the centre that is furthest behind the others. It does not say that its care is unsafe.",
      ),
    );
  },
};

const MONEY = ["expected_minor", "late_minor", "under_minor", "expenses_minor"];
const moneyCard: Card = {
  name: "money",
  draw: (card, both, page) => {
    const { el } = page.work;
    const n = lastFull(both, "months");
    const period = both.network.months[n];
    card.appendChild(el("h2", undefined, "Money in short"));
    const total = both.network.total.months[n];
    const spent = (code: string) => code.startsWith("expenses_minor");
    const rows = measures(both.network).filter(
      (one) =>
        MONEY.includes(one.code.split("/")[0]!) &&
        !(spent(one.code) && total && !one.value(total)),
    );
    if (!period || !rows.length) {
      card.appendChild(
        el(
          "p",
          undefined,
          partly(page.missing, "No invoice or rate is recorded."),
        ),
      );
      return;
    }
    card.appendChild(
      el(
        "p",
        undefined,
        `${title("months", period)}, the last full month. Invoices for newer care may not be due yet.`,
      ),
    );
    drawTable(
      page.work,
      card,
      "Money in short",
      ["Amount", everyone(page.missing), ...both.places.map((one) => one.name)],
      rows.map((measure) => ({
        code: measure.code,
        label: measure.label,
        cells: [
          both.network.total.months[n],
          ...both.places.map((one) => one.months[n]?.figures),
        ].map((one) => {
          const value = one ? measure.value(one) : null;
          return { text: value === null ? null : measure.show(value) };
        }),
      })),
    );
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        `${rows.some((one) => spent(one.code)) ? "" : `${partly(page.missing, "No expense was approved in this month.")} `}This is no profit. Pay, rent and payments that arrived are not recorded.`,
      ),
    );
  },
};

const unknownCard: Card = {
  name: "unknown",
  draw: (card, both, page) => {
    const { el, mark, button } = page.work;
    card.appendChild(el("h2", undefined, "What nobody can tell you yet"));
    const list = el("ul", "dc-work-list");
    for (const kpi of library(null)) {
      if (kpi.gap?.urgency !== 1) continue;
      const item = el("li", "dc-work-item");
      mark(item, "unknown", kpi.code);
      item.appendChild(el("strong", undefined, kpi.name));
      item.appendChild(el("p", undefined, kpi.gap.why));
      list.appendChild(item);
    }
    const late = untyped(both);
    if (late.length)
      list.appendChild(
        el(
          "li",
          "dc-work-item",
          `Infections, outcomes and training of last month at ${listed(late)}. The monthly form is not filled in.`,
        ),
      );
    card.appendChild(list);
    card.appendChild(
      button("See all gaps", "open", "Strategy and gaps", () =>
        page.open("Strategy and gaps"),
      ),
    );
  },
};

export function mountExecutive(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(
    root,
    operations,
    "CEO view: the last full week",
    ({ network }) => {
      const n = lastIndex(network.weeks, (week) => week.complete);
      const safety = network.actions.filter((one) => one.priority === "safety");
      return [
        // The sentence about sessions. The others are on the page of all centres.
        ...inShort(network).slice(0, 1),
        ...(network.total.weeks[n]?.centres
          ? [
              safety.length
                ? `${many(safety.length, "safety task waits", "safety tasks wait")} at ${many(new Set(safety.map((one) => one.site_id)).size, "centre", "centres")}.`
                : "No safety task waits.",
            ]
          : []),
      ];
    },
    [signalsCard, decisionsCard, glanceCard, moneyCard, unknownCard],
  );
}
