import type { Period } from "../generated/client.ts";
import { lastIndex, type Span } from "./figures.js";
import type { createWork } from "../shell/work.js";

export type Work = ReturnType<typeof createWork>;

// One hue, because every small chart holds one centre. Text never wears it.
export const STYLES = `
.dc-net { grid-template-columns: minmax(0, 1fr); }
.dc-net-scroll { overflow-x: auto; }
.dc-net table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
.dc-net th, .dc-net td { padding: 8px 10px; border-bottom: 1px solid var(--dc-line); text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.dc-net th { font-weight: 600; }
.dc-net th[scope="col"] { white-space: normal; min-width: 84px; vertical-align: bottom; }
.dc-net th[scope="row"] { text-align: left; white-space: normal; min-width: 180px; font-weight: 500; }
.dc-net tr:first-child th:first-child { text-align: left; }
.dc-net-low { font-weight: 700; }
.dc-net-low::before { content: "▼ "; }
.dc-net-tasks { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.dc-net-task { display: grid; grid-template-columns: 2rem minmax(0, 1fr); gap: 4px 8px; border: 1px solid var(--dc-line); border-radius: 8px; padding: 10px 12px; }
.dc-net-rank { font-weight: 700; }
.dc-net-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; }
.dc-net .dc-work-item h3, .dc-net .dc-net-chart h3 { margin-top: 0; }
.dc-net-chart { border: 1px solid var(--dc-line); border-radius: 8px; padding: 12px; min-width: 0; }
.dc-net-plot { position: relative; display: flex; gap: 2px; align-items: flex-end; height: 110px; margin-top: 22px; border-bottom: 1px solid var(--dc-line); }
.dc-net-slot { position: relative; flex: 1; height: 100%; display: flex; align-items: flex-end; justify-content: center; }
.dc-net-slot:hover { background: #eef2f5; }
.dc-net-bar { width: 100%; max-width: 24px; min-height: 1px; border-radius: 4px 4px 0 0; background: #2a78d6; }
.dc-net-open { background: #b7d3f6; }
.dc-net-cap { position: absolute; left: 50%; transform: translateX(-50%); font-size: 0.75rem; white-space: nowrap; }
.dc-net-goal { position: absolute; left: 0; right: 0; border-top: 1.5px dashed #526375; z-index: 1; pointer-events: none; }
.dc-net-ends { display: flex; justify-content: space-between; font-size: 0.75rem; color: #526375; margin-top: 4px; }
.dc-net-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
.dc-net-tile { border: 1px solid var(--dc-line); border-radius: 8px; padding: 12px; min-width: 0; }
.dc-net-big { font-size: 1.7rem; font-weight: 650; line-height: 1.2; }
.dc-net-rows { display: grid; gap: 8px; }
.dc-net-row { display: grid; grid-template-columns: minmax(120px, 220px) minmax(0, 1fr) 6rem; gap: 10px; align-items: center; font-size: 0.9rem; }
.dc-net-row > :last-child { text-align: right; font-variant-numeric: tabular-nums; }
.dc-net-track { height: 14px; border-left: 1px solid #7b8a99; }
.dc-net-fill { height: 100%; min-width: 1px; border-radius: 0 4px 4px 0; background: #2a78d6; }
.dc-net-tag { display: inline-block; padding: 1px 8px; border: 1px solid #7b8a99; border-radius: 999px; font-size: 0.78rem; font-weight: 600; white-space: nowrap; }
.dc-net-counted { background: #e6f4ea; border-color: #0d652d; color: #0d652d; }
.dc-net-typed { background: #fff4d6; border-color: #7a4d00; color: #7a4d00; }
.dc-net-none { background: #fff; color: #526375; border-style: dashed; }
.dc-net details { border: 1px solid var(--dc-line); border-radius: 8px; padding: 10px 12px; margin: 0 0 8px; }
.dc-net summary { cursor: pointer; min-height: 28px; }
.dc-net dl { display: grid; grid-template-columns: minmax(110px, 170px) minmax(0, 1fr); gap: 6px 12px; margin: 10px 0 0; font-size: 0.9rem; }
.dc-net dt { color: #526375; }
.dc-net dd { margin: 0; overflow-wrap: anywhere; }
`;

// A date without a time. The zone of the browser must not move it.
const day = (date: string): string =>
  new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
export const monthName = (date: string): string =>
  new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
export const title = (which: Span, period: Period): string =>
  `${which === "weeks" ? `${day(period.start)} to ${day(period.end)}` : monthName(period.start)}${period.complete ? "" : ", so far"}`;

export type Row = {
  code: string;
  label: string;
  // One for each heading. Null is shown as unknown.
  cells: { text: string | null; low?: boolean }[];
};

/** A table that scrolls on its own when the screen is narrow. */
export function drawTable(
  { el, mark }: Work,
  card: HTMLElement,
  name: string,
  heads: string[],
  rows: Row[],
): void {
  const table = el("table");
  const head = el("tr");
  for (const text of heads) {
    const cell = el("th", undefined, text);
    cell.setAttribute("scope", "col");
    head.appendChild(cell);
  }
  table.appendChild(head);
  for (const { code, label, cells } of rows) {
    const row = el("tr");
    mark(row, "measure", code);
    const first = el("th", undefined, label);
    first.setAttribute("scope", "row");
    row.appendChild(first);
    for (const { text, low } of cells) {
      const cell = el("td", low ? "dc-net-low" : undefined, text ?? "Unknown");
      if (low) mark(cell, "low");
      row.appendChild(cell);
    }
    table.appendChild(row);
  }
  const box = el("div", "dc-net-scroll");
  box.setAttribute("tabindex", "0");
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", name);
  box.appendChild(table);
  card.appendChild(box);
}

export type Trends = {
  label: string;
  which: Span;
  periods: Period[];
  series: { name: string; values: (number | null)[] }[];
  show: (value: number) => string;
  // The fixed upper end and the line of the target, if there are any.
  top?: number | undefined;
  goal?: number | undefined;
};

/** One small chart for each centre, all on the same scale. */
export function drawTrends(
  { el, mark }: Work,
  card: HTMLElement,
  { label, which, periods, series, show, top: fixed, goal }: Trends,
): void {
  const top =
    fixed ??
    Math.max(1e-9, ...series.flatMap((one) => one.values.map((v) => v ?? 0)));
  const charts = el("div", "dc-net-charts");
  for (const { name, values } of series) {
    const chart = el("div", "dc-net-chart");
    mark(chart, "chart", name);
    chart.appendChild(el("h3", undefined, name));
    const plot = el("div", "dc-net-plot");
    plot.setAttribute("role", "img");
    plot.setAttribute(
      "aria-label",
      `${label}, ${name}: ${periods
        .map((period, n) => {
          const value = values[n] ?? null;
          return `${title(which, period)} ${value === null ? "unknown" : show(value)}`;
        })
        .join("; ")}`,
    );
    const labelled = lastIndex(
      values,
      (value, n) => value !== null && periods[n]!.complete,
    );
    const newest =
      labelled >= 0 ? labelled : lastIndex(values, (v) => v !== null);
    periods.forEach((period, n) => {
      const value = values[n] ?? null;
      const slot = el("div", "dc-net-slot");
      slot.title = `${title(which, period)}: ${value === null ? "unknown" : show(value)}`;
      if (value !== null) {
        const height = `${Math.min(100, (100 * value) / top)}%`;
        const bar = el(
          "div",
          period.complete ? "dc-net-bar" : "dc-net-bar dc-net-open",
        );
        bar.style.height = height;
        mark(bar, "bar", period.complete ? "full" : "open");
        slot.appendChild(bar);
        if (n === newest) {
          const cap = el("span", "dc-net-cap", show(value));
          // Above the line of the target as well.
          cap.style.bottom = `calc(${goal === undefined ? height : `max(${height}, ${(100 * goal) / top}%)`} + 3px)`;
          slot.appendChild(cap);
        }
      }
      plot.appendChild(slot);
    });
    if (goal !== undefined) {
      const line = el("div", "dc-net-goal");
      line.style.bottom = `${(100 * goal) / top}%`;
      plot.appendChild(line);
    }
    chart.appendChild(plot);
    const ends = el("div", "dc-net-ends");
    for (const period of [periods[0]!, periods[periods.length - 1]!])
      ends.appendChild(
        el(
          "span",
          undefined,
          which === "weeks" ? day(period.start) : monthName(period.start),
        ),
      );
    chart.appendChild(ends);
    charts.appendChild(chart);
  }
  card.appendChild(charts);
}

/** Bars side by side, each with its name and its number. */
export function drawRows(
  { el, mark }: Work,
  card: HTMLElement,
  rows: { code: string; label: string; value: number; text: string }[],
  top: number,
): void {
  const list = el("div", "dc-net-rows");
  for (const { code, label, value, text } of rows) {
    const row = el("div", "dc-net-row");
    mark(row, "row", code);
    row.appendChild(el("span", undefined, label));
    const track = el("div", "dc-net-track");
    const fill = el("div", "dc-net-fill");
    fill.style.width = `${top ? Math.min(100, (100 * value) / top) : 0}%`;
    track.appendChild(fill);
    row.appendChild(track);
    row.appendChild(el("span", undefined, text));
    list.appendChild(row);
  }
  card.appendChild(list);
}
