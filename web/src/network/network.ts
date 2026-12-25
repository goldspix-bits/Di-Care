import type { Figures, Network, Period } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";
import {
  inShort,
  lastIndex,
  measures,
  money,
  toDo,
  type Measure,
  type Span,
} from "./figures.js";

export type NetworkOperations = { read: () => Promise<Network> };

// One hue, because every small chart holds one centre. Text never wears it.
const STYLES = `
.dc-net-scroll { overflow-x: auto; }
.dc-net table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
.dc-net th, .dc-net td { padding: 8px 10px; border-bottom: 1px solid var(--dc-line); text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.dc-net th { font-weight: 600; }
.dc-net th[scope="row"] { text-align: left; white-space: normal; min-width: 180px; font-weight: 500; }
.dc-net tr:first-child th:first-child { text-align: left; }
.dc-net-low { font-weight: 700; }
.dc-net-low::before { content: "▼ "; }
.dc-net-tasks { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.dc-net-task { display: grid; grid-template-columns: 2rem minmax(0, 1fr); gap: 4px 8px; border: 1px solid var(--dc-line); border-radius: 8px; padding: 10px 12px; }
.dc-net-rank { font-weight: 700; }
.dc-net-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; }
.dc-net-chart { border: 1px solid var(--dc-line); border-radius: 8px; padding: 12px; min-width: 0; }
.dc-net-plot { position: relative; display: flex; gap: 2px; align-items: flex-end; height: 110px; margin-top: 22px; border-bottom: 1px solid var(--dc-line); }
.dc-net-slot { position: relative; flex: 1; height: 100%; display: flex; align-items: flex-end; justify-content: center; }
.dc-net-slot:hover { background: #eef2f5; }
.dc-net-bar { width: 100%; max-width: 24px; min-height: 1px; border-radius: 4px 4px 0 0; background: #2a78d6; }
.dc-net-open { background: #b7d3f6; }
.dc-net-cap { position: absolute; left: 50%; transform: translateX(-50%); font-size: 0.75rem; white-space: nowrap; }
.dc-net-goal { position: absolute; left: 0; right: 0; border-top: 1.5px dashed #526375; z-index: 1; pointer-events: none; }
.dc-net-ends { display: flex; justify-content: space-between; font-size: 0.75rem; color: #526375; margin-top: 4px; }
`;
const PRIORITIES = { safety: "Safety", money: "Money", routine: "Routine" };
const ALL = "All centres";
// Enough to begin with. The comparison follows below.
const FIRST = 6;

/** For the head office: every centre side by side. It changes nothing. */
export function mountNetwork(
  root: HTMLElement,
  operations: NetworkOperations,
): () => void {
  let found: Network | null = null;
  let trouble: string | null = null;
  let latest = 0;
  let chosen = "";
  let measured = "scans";
  let span: Span = "weeks";
  let centre = "";
  let whole = false;
  const work = createWork(root, { render, look, refusals: {}, me: "" });
  const { el, mark, button, part } = work;
  work.view.className += " dc-net";
  work.view.appendChild(el("style", undefined, STYLES));
  for (const name of ["top", "actions", "compare", "trend"])
    work.add(name, "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const answer = await operations.read();
      if (work.closed() || mine !== latest) return;
      found = answer;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This page may be out of date.";
    }
    render();
  }

  // A date without a time. The zone of the browser must not move it.
  const day = (date: string): string =>
    new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    });
  const month = (date: string): string =>
    new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    });
  const title = (which: Span, period: Period): string =>
    `${which === "weeks" ? `${day(period.start)} to ${day(period.end)}` : month(period.start)}${period.complete ? "" : ", so far"}`;
  const id = (one: { site_id: string; entity_id: string | null }): string =>
    `${one.site_id}/${one.entity_id ?? ""}`;

  function drawTop(card: HTMLElement): void {
    card.appendChild(el("h2", undefined, "Last full week in short"));
    if (trouble) {
      const node = el("p", "dc-work-note dc-work-bad", trouble);
      node.setAttribute("role", "alert");
      card.appendChild(node);
    }
    if (found) {
      for (const line of inShort(found)) {
        const node = el("p", undefined, line);
        mark(node, "short");
        card.appendChild(node);
      }
      card.appendChild(
        el(
          "p",
          "dc-work-small",
          `As of ${new Date(found.as_of).toLocaleString()}. Only sums are shown here, and no patient.`,
        ),
      );
    } else if (!trouble) card.appendChild(el("p", undefined, "Loading."));
    card.appendChild(button("Refresh", "refresh", "true", () => void look()));
  }

  function drawActions(card: HTMLElement, network: Network): void {
    card.appendChild(
      el("h2", undefined, "What needs action, the most urgent first"),
    );
    const names = new Map(network.centres.map((one) => [id(one), one.name]));
    card.appendChild(
      work.choice(
        "Centre",
        "centre",
        centre,
        [["", ALL], ...names],
        (value) => {
          centre = value;
          render();
        },
      ),
    );
    const shown = network.actions.filter(
      (one) => !centre || id(one) === centre,
    );
    if (!shown.length)
      card.appendChild(el("p", undefined, "Nothing waits for anybody."));
    const list = el("ol", "dc-net-tasks");
    const first = whole ? shown : shown.slice(0, FIRST);
    first.forEach((action, n) => {
      const item = el("li", "dc-net-task");
      mark(item, "action", action.kind);
      item.appendChild(el("span", "dc-net-rank", `${n + 1}.`));
      const body = el("div");
      const head = el("p");
      head.appendChild(
        el("strong", undefined, names.get(id(action)) ?? action.site_id),
      );
      head.appendChild(
        el("span", "dc-work-small", ` · ${PRIORITIES[action.priority]}`),
      );
      body.appendChild(head);
      body.appendChild(el("p", undefined, toDo(action)));
      const facts = [
        action.owners.length
          ? `${action.owner_by === "task" ? "Owner" : "To act"}: ${action.owners.join(", ")}`
          : "Nobody here has the role to act. Ask an administrator.",
        ...action.amounts.map(
          (sum) => `Amount: ${money(sum.amount_minor, sum.currency)}`,
        ),
        ...(action.due_at
          ? [`Since ${new Date(action.due_at).toLocaleString()}`]
          : []),
      ];
      body.appendChild(el("p", "dc-work-small", facts.join(" · ")));
      item.appendChild(body);
      list.appendChild(item);
    });
    card.appendChild(list);
    if (shown.length > FIRST)
      card.appendChild(
        button(
          whole ? `Show the first ${FIRST}` : `Show all ${shown.length}`,
          "whole",
          "true",
          () => {
            whole = !whole;
            render();
          },
        ),
      );
  }

  const low = (network: Network, measure: Measure, value: number | null) =>
    measure.code === "scans" && value !== null && value <= network.scan_target;

  function drawCompare(card: HTMLElement, network: Network): void {
    card.appendChild(el("h2", undefined, "Centres side by side"));
    const periods = (["weeks", "months"] as const).flatMap((which) =>
      network[which]
        .map((period, n) => ({ which, n, period }))
        .filter(({ n }) => network.total[which][n]?.centres)
        .reverse()
        .map((one) => ({ ...one, code: `${one.which}/${one.period.start}` })),
    );
    const now =
      periods.find((one) => one.code === chosen) ??
      periods.find((one) => one.period.complete) ??
      periods[0];
    if (!now) {
      card.appendChild(el("p", undefined, "No centre has a booking yet."));
      return;
    }
    card.appendChild(
      work.choice(
        "Period",
        "period",
        now.code,
        periods.map((one) => [
          one.code,
          `${one.which === "weeks" ? "Week" : "Month"}: ${title(one.which, one.period)}`,
        ]),
        (value) => {
          chosen = value;
          render();
        },
      ),
    );
    const columns: [string, Figures | undefined][] = [
      [ALL, network.total[now.which][now.n]],
      ...network.centres.map((one): [string, Figures | undefined] => [
        one.name,
        one.trend[now.which][now.n],
      ]),
    ];
    const table = el("table");
    const head = el("tr");
    head.appendChild(el("th", undefined, "Measure"));
    for (const [name] of columns) {
      const cell = el("th", undefined, name);
      cell.setAttribute("scope", "col");
      head.appendChild(cell);
    }
    table.appendChild(head);
    for (const measure of measures(network)) {
      const row = el("tr");
      mark(row, "measure", measure.code);
      const label = el("th", undefined, measure.label);
      label.setAttribute("scope", "row");
      row.appendChild(label);
      for (const [, one] of columns) {
        const value = one ? measure.value(one) : null;
        const missed = low(network, measure, value);
        const cell = el(
          "td",
          missed ? "dc-net-low" : undefined,
          value === null ? "Unknown" : measure.show(value),
        );
        if (missed) mark(cell, "low");
        row.appendChild(cell);
      }
      table.appendChild(row);
    }
    const seen = el("tr");
    const label = el("th", undefined, "Last session recorded");
    label.setAttribute("scope", "row");
    seen.appendChild(label);
    seen.appendChild(el("td", undefined, ""));
    for (const one of network.centres)
      seen.appendChild(
        el(
          "td",
          undefined,
          one.last_recorded_at
            ? new Date(one.last_recorded_at).toLocaleDateString()
            : "Never",
        ),
      );
    table.appendChild(seen);
    const box = el("div", "dc-net-scroll");
    box.setAttribute("tabindex", "0");
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", "Centres side by side");
    box.appendChild(table);
    card.appendChild(box);
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        `▼ marks a share of scans that misses the target of more than ${network.scan_target}%. Unknown means that this centre recorded nothing to count.`,
      ),
    );
  }

  function drawTrend(card: HTMLElement, network: Network): void {
    card.appendChild(el("h2", undefined, "How it changed"));
    const offered = measures(network).filter((one) => one.chart);
    const measure = offered.find((one) => one.code === measured) ?? offered[0]!;
    const row = el("div", "dc-work-row");
    row.appendChild(
      work.choice(
        "Measure",
        "measure",
        measure.code,
        offered.map((one) => [one.code, one.label]),
        (value) => {
          measured = value;
          render();
        },
      ),
    );
    row.appendChild(
      work.choice(
        "By",
        "span",
        span,
        [
          ["weeks", "Week"],
          ["months", "Month"],
        ],
        (value) => {
          span = value === "months" ? "months" : "weeks";
          render();
        },
      ),
    );
    card.appendChild(row);
    const which = span;
    // Not before the first booking anywhere. Every chart has the same scale.
    const first = Math.max(
      0,
      network.total[which].findIndex((one) => one.centres),
    );
    const periods = network[which].slice(first);
    const series = network.centres.map((one) => ({
      name: one.name,
      values: one.trend[which].slice(first).map((f) => measure.value(f)),
    }));
    const top =
      measure.top ??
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
        `${measure.label}, ${name}: ${periods
          .map((period, n) => {
            const value = values[n] ?? null;
            return `${title(which, period)} ${value === null ? "unknown" : measure.show(value)}`;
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
        slot.title = `${title(which, period)}: ${value === null ? "unknown" : measure.show(value)}`;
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
            const cap = el("span", "dc-net-cap", measure.show(value));
            // Above the line of the target as well.
            const over =
              measure.code === "scans"
                ? `max(${height}, ${network.scan_target}%)`
                : height;
            cap.style.bottom = `calc(${over} + 3px)`;
            slot.appendChild(cap);
          }
        }
        plot.appendChild(slot);
      });
      if (measure.code === "scans") {
        const goal = el("div", "dc-net-goal");
        goal.style.bottom = `${network.scan_target}%`;
        plot.appendChild(goal);
      }
      chart.appendChild(plot);
      const ends = el("div", "dc-net-ends");
      for (const period of [periods[0]!, periods[periods.length - 1]!])
        ends.appendChild(
          el(
            "span",
            undefined,
            which === "weeks" ? day(period.start) : month(period.start),
          ),
        );
      chart.appendChild(ends);
      charts.appendChild(chart);
    }
    card.appendChild(charts);
    card.appendChild(
      el(
        "p",
        "dc-work-small",
        `The light bar is the ${which === "weeks" ? "week" : "month"} that still runs. A gap means unknown.${measure.code === "scans" ? ` The dashed line is the target, ${network.scan_target}%.` : ""}`,
      ),
    );
  }

  function render(): void {
    const network = found;
    part("top", [found, trouble], drawTop);
    if (!network) return;
    part("actions", [network.actions, centre, whole], (card) =>
      drawActions(card, network),
    );
    part("compare", [network, chosen], (card) => drawCompare(card, network));
    part("trend", [network, measured, span], (card) =>
      drawTrend(card, network),
    );
  }

  render();
  void look();
  return work.close;
}
