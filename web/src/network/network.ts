import type { Figures, Network } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";
import { drawTable, drawTrends, STYLES, title } from "./panels.js";
import {
  everyone,
  freshness,
  inShort,
  measures,
  money,
  partly,
  toDo,
  type Measure,
  type Span,
} from "./figures.js";

export type NetworkOperations = { read: () => Promise<Network> };

const PRIORITIES = { safety: "Safety", money: "Money", routine: "Routine" };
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
        const node = el("p", undefined, partly(found.waiting ?? 0, line));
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
      for (const line of freshness([found]))
        card.appendChild(el("p", "dc-work-small", line));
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
        [["", everyone(network.waiting ?? 0)], ...names],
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
      card.appendChild(
        el(
          "p",
          undefined,
          partly(
            centre ? 0 : (network.waiting ?? 0),
            "Nothing waits for anybody.",
          ),
        ),
      );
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
      card.appendChild(
        el(
          "p",
          undefined,
          partly(network.waiting ?? 0, "No centre has a booking yet."),
        ),
      );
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
      [everyone(network.waiting ?? 0), network.total[now.which][now.n]],
      ...network.centres.map((one): [string, Figures | undefined] => [
        one.name,
        one.trend[now.which][now.n],
      ]),
    ];
    drawTable(
      work,
      card,
      "Centres side by side",
      ["Measure", ...columns.map(([name]) => name)],
      [
        ...measures(network).map((measure) => ({
          code: measure.code,
          label: measure.label,
          cells: columns.map(([, one]) => {
            const value = one ? measure.value(one) : null;
            return {
              text: value === null ? null : measure.show(value),
              low: low(network, measure, value),
            };
          }),
        })),
        {
          code: "last_recorded",
          label: "Last session recorded",
          cells: [
            { text: "" },
            ...network.centres.map((one) => ({
              text: one.last_recorded_at
                ? new Date(one.last_recorded_at).toLocaleDateString()
                : "Never",
            })),
          ],
        },
      ],
    );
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
    drawTrends(work, card, {
      label: measure.label,
      which,
      periods,
      series: network.centres.map((one) => ({
        name: one.name,
        values: one.trend[which].slice(first).map((f) => measure.value(f)),
      })),
      show: measure.show,
      top: measure.top,
      goal: measure.code === "scans" ? network.scan_target : undefined,
    });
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
    // The centre that somebody chose can be missing in a newer answer.
    if (network.centres.every((one) => id(one) !== centre)) centre = "";
    part("actions", [network, centre, whole], (card) =>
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
