// One centre for the head office: the same figures as on the other pages, no patient.
import { everyone } from "./figures.js";
import { moneyRows } from "./finance.js";
import type { Span } from "./figures.js";
import {
  AREAS,
  lastFull,
  latest,
  latestOfAll,
  together,
  library,
  placeId,
  shown,
  spanOf,
  type Both,
  type Kpi,
  type Place,
} from "./library.js";
import {
  behind,
  drawActions,
  mountPage,
  pickOne,
  tag,
  type Card,
  type Page,
  type PageOperations,
} from "./page.js";
import { drawTable, drawTrends, title } from "./panels.js";
import { change } from "./strategy.js";
import { drawExpiring, drawMachines, drawStock } from "./supply.js";

const SIGNALS = [
  "came",
  "four_hours",
  "staffing",
  "water_days",
  "stock_short",
  "late_value",
];
const chosen = (both: Both, page: Page): Place | undefined =>
  both.places.find((one) => one.id === page.picked.get("centre")) ??
  both.places[0];
/** The same answers, with one centre only. */
const only = (both: Both, place: Place): Both => ({ ...both, places: [place] });

/** A card about the chosen centre. Without a centre there is none. */
const about = (
  name: string,
  heading: string,
  draw: (card: HTMLElement, place: Place, both: Both, page: Page) => void,
  // It says nothing about the other centres.
  alone = true,
): Card => ({
  name,
  draw: (card, both, page) => {
    const place = chosen(both, page);
    if (!place) return;
    card.appendChild(
      page.work.el("h2", undefined, `${heading}: ${place.name}`),
    );
    if (alone) page.missing = 0;
    draw(card, place, both, page);
  },
});

const signalsCard: Card = {
  name: "signals",
  draw: (card, both, page) => {
    const { el, mark } = page.work;
    const place = chosen(both, page);
    if (!place) {
      card.appendChild(el("p", undefined, "You can read no centre."));
      return;
    }
    const [field] = pickOne(
      page,
      "Centre",
      "centre",
      both.places.map((one) => [one.id, one.name]),
    );
    card.appendChild(field);
    const centre = both.network.centres.find(
      (one) => placeId(one) === place.id,
    );
    const { stations } = both.care.centres.find(
      (one) => placeId(one) === place.id,
    )!;
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        `${stations.toLocaleString()} ${stations === 1 ? "station" : "stations"}. ${centre?.last_recorded_at ? `Last record of a session: ${new Date(centre.last_recorded_at).toLocaleString()}.` : "No session is recorded yet."}`,
      ),
    );
    const all = library(both.currency);
    const at = both.places.indexOf(place);
    const tiles = el("div", "dc-net-tiles");
    for (const code of SIGNALS) {
      const kpi = all.find((one) => one.code === code)!;
      const values = latest(both, kpi);
      const tile = el("div", "dc-net-tile");
      mark(tile, "signal", code);
      tile.appendChild(el("p", undefined, kpi.name));
      tile.appendChild(el("p", "dc-net-big", shown(kpi, values[at] ?? null)));
      tile.appendChild(
        el(
          "p",
          "dc-work-small",
          [
            spanOf(kpi) === "weeks" ? "Last full week" : "Last full month",
            change(only(both, place), kpi),
            `${everyone(page.missing)}: ${shown(kpi, latestOfAll(both, kpi))}`,
          ]
            .filter(Boolean)
            .join(". "),
        ),
      );
      if (behind(kpi, values).includes(at))
        tile.appendChild(
          el("p", "dc-work-small", "▼ Furthest behind the others"),
        );
      tiles.appendChild(tile);
    }
    card.appendChild(tiles);
  },
};

const waitsCard = about("waits", "What waits", (card, place, both, page) =>
  drawActions(
    page,
    card,
    both,
    both.network.actions.filter((one) => placeId(one) === place.id),
  ),
);

const AREA_ORDER = Object.keys(AREAS) as Kpi["area"][];
const compareCard = about(
  "compare",
  "Every figure",
  (card, place, both, page) => {
    const { el } = page.work;
    const at = both.places.indexOf(place);
    const all = library(both.currency).filter((one) => one.parts);
    for (const area of AREA_ORDER) {
      const kpis = all.filter((one) => one.area === area);
      card.appendChild(el("h3", undefined, AREAS[area]));
      drawTable(
        page.work,
        card,
        AREAS[area],
        [
          "Measure",
          place.name,
          everyone(page.missing),
          "Best centre",
          "Period",
        ],
        kpis.map((kpi) => {
          const values = latest(both, kpi);
          const best = behind(kpi, values, "first")[0];
          return {
            code: kpi.code,
            label: `${kpi.name}${kpi.state === "typed" ? " (typed)" : ""}`,
            cells: [
              {
                text: values[at] == null ? null : shown(kpi, values[at]),
                low: behind(kpi, values).includes(at),
              },
              { text: shown(kpi, latestOfAll(both, kpi)) },
              { text: best === undefined ? "–" : shown(kpi, values[best]!) },
              { text: spanOf(kpi) === "weeks" ? "Week" : "Month" },
            ],
          };
        }),
      );
    }
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        "The last full week or month. ▼ marks a figure where this centre is furthest behind the others. A dash means that there is no better or worse, or that all are the same. Typed totals come from the centre, and nobody checks them against records.",
      ),
    );
  },
  false,
);

const trendCard = about(
  "trend",
  "How it changed",
  (card, place, both, page) => {
    const { el } = page.work;
    const kpis = library(both.currency).filter((one) => one.parts);
    const [measure, code] = pickOne(
      page,
      "Measure",
      "measure",
      kpis.map((one) => [one.code, one.name]),
    );
    const kpi = kpis.find((one) => one.code === code)!;
    const typed = kpi.state === "typed";
    const [by, which] = pickOne(
      page,
      "By",
      "span",
      typed
        ? [["months", "Month"]]
        : [
            ["weeks", "Week"],
            ["months", "Month"],
          ],
    ) as [HTMLElement, Span];
    const row = el("div", "dc-work-row");
    row.appendChild(measure);
    row.appendChild(by);
    card.appendChild(row);
    const note = el("p");
    note.appendChild(tag(page.work, kpi.state));
    card.appendChild(note);
    const from = Math.max(
      0,
      both.network[which].findIndex(
        (_, n) => both.network.total[which][n]?.centres,
      ),
    );
    const upTo = typed ? lastFull(both, which) + 1 : undefined;
    const values = (places: Place[]) =>
      both.network[which]
        .map((_, n) => together(both, kpi, places, which, n))
        .slice(from, upTo);
    drawTrends(page.work, card, {
      label: kpi.name,
      which,
      periods: both.network[which].slice(from, upTo),
      series: [
        { name: place.name, values: values([place]) },
        { name: everyone(page.missing), values: values(both.places) },
      ],
      show: (value) => shown(kpi, value),
      top: kpi.top,
    });
    card.appendChild(el("p", "dc-work-small", "A gap means unknown."));
  },
  false,
);

const stockCard = about("stock", "Stock", (card, place, _, page) => {
  drawStock(page, card, [place]);
  card.appendChild(page.work.el("h3", undefined, "Expires soon"));
  drawExpiring(page, card, [place]);
});
const machinesCard = about("machines", "Machines", (card, place, _, page) =>
  drawMachines(page, card, [place]),
);
const moneyCard = about("money", "Money", (card, place, both, page) => {
  const { el } = page.work;
  const n = lastFull(both, "months");
  const rows = moneyRows(both);
  if (!rows.length) {
    card.appendChild(el("p", undefined, "No invoice or rate is recorded."));
    return;
  }
  const at = [n - 1, n].filter((one) => both.network.months[one]);
  drawTable(
    page.work,
    card,
    "Money of this centre",
    ["Amount", ...at.map((one) => title("months", both.network.months[one]!))],
    rows.map((measure) => ({
      code: measure.code,
      label: measure.label,
      cells: at.map((one) => {
        const figures = place.months[one]?.figures;
        const value = figures ? measure.value(figures) : null;
        return { text: value === null ? null : measure.show(value) };
      }),
    })),
  );
  card.appendChild(
    el(
      "p",
      "dc-work-small",
      "This is no profit. Pay, rent and payments that arrived are not recorded.",
    ),
  );
});

export function mountOneCentre(
  root: HTMLElement,
  operations: PageOperations,
): () => void {
  return mountPage(
    root,
    operations,
    "One centre",
    () => ["Everything that the head office knows about one centre."],
    [
      signalsCard,
      waitsCard,
      compareCard,
      trendCard,
      stockCard,
      machinesCard,
      moneyCard,
    ],
  );
}
