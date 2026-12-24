import type {
  UsageDecision,
  UsageReport,
  UsageView,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { refusal } from "../shell/words.js";

export type UsageOperations = {
  me: string;
  read: () => Promise<UsageView>;
  choose: (input: { key: string; body: UsageDecision }) => Promise<unknown>;
  createIdempotencyKey?: () => string;
  now?: () => number;
};

const EVENTS = {
  install: "Installed",
  upgrade: "New version",
  week: "One week",
};

function contents(report: UsageReport): string {
  const kind =
    report.deployment_type === "managed" ? "managed for you" : "self-hosted";
  const week = report.week_start
    ? `, week of ${report.week_start}, scanning used: ${report.scan_used ? "yes" : "no"}`
    : "";
  return `${EVENTS[report.event]}: number ${report.deployment_id}, ${kind}, version ${report.release}${week}.`;
}

/** For an administrator: what this installation tells the project, and the switch. */
export function mountUsage(
  root: HTMLElement,
  operations: UsageOperations,
): () => void {
  let view: UsageView | null = null;
  let trouble: string | null = null;
  let latest = 0;
  const work = createWork(root, {
    render,
    look,
    refusals: {
      usage_changed:
        "Somebody else changed this in the meantime. Look at it again. Nothing was saved.",
      off_by_configuration:
        "The configuration of this installation switches reports off.",
    },
    me: operations.me,
    createIdempotencyKey: operations.createIdempotencyKey,
  });
  const { el, mark, button, part } = work;
  work.add("usage", "dc-work-card");

  async function look(): Promise<void> {
    const mine = ++latest;
    try {
      const found = await operations.read();
      if (work.closed() || mine !== latest) return;
      view = found;
      trouble = null;
    } catch (error) {
      if (work.closed() || mine !== latest) return;
      trouble = refusal(error) ?? "No answer. This page may be out of date.";
    }
    render();
  }

  function choose(reporting: boolean): void {
    const body: UsageDecision = {
      chosen_at: new Date((operations.now ?? Date.now)()).toISOString(),
      reporting,
      seen: view?.choice?.choice ?? 0,
    };
    void work.submit("usage", async (key) => {
      await operations.choose({ key, body });
      return reporting ? "Reports are on." : "Reports are off.";
    });
  }

  function render(): void {
    if (work.closed()) return;
    const busy = work.busy("usage");
    part("usage", [view, trouble, busy], (card) => {
      card.appendChild(
        el("h2", undefined, "What this installation tells the project"),
      );
      work.result(card, "usage");
      if (trouble) card.appendChild(el("p", "dc-work-bad", trouble));
      if (!view) return;
      const on = view.choice?.reporting ?? false;
      const state = el(
        "p",
        undefined,
        view.off_by_configuration
          ? "Reports are off. The configuration says so."
          : !view.choice
            ? "Nothing was sent yet. Reports start after you continue here."
            : on
              ? "Reports are on."
              : "Reports are off.",
      );
      mark(state, "usage-state", view.choice ? (on ? "on" : "off") : "none");
      card.appendChild(state);
      for (const text of [
        "Purpose: the project learns how many installations exist, which versions they run and whether they scan dialyzers.",
        "When: once after the setup, once after each upgrade, and once a week.",
        view.destination
          ? `Where to: ${view.destination}. Single reports are deleted there after 90 days.`
          : "Where to: this version has no address, so nothing is sent even when reports are on.",
        "Never sent: patients, staff, sessions, numbers of scans, names of computers or organisations.",
        "This is everything a report contains, with the values of this installation:",
        ...view.preview.map(contents),
      ])
        card.appendChild(el("p", undefined, text));
      if (!view.off_by_configuration) {
        const row = el("div", "dc-work-row");
        if (!on)
          row.appendChild(
            button(
              view.choice ? "Switch reports on" : "Continue with reports on",
              "usage-on",
              "true",
              () => choose(true),
              busy,
            ),
          );
        if (on || !view.choice)
          row.appendChild(
            button(
              view.choice ? "Switch reports off" : "Keep reports off",
              "usage-off",
              "true",
              () => choose(false),
              busy,
            ),
          );
        card.appendChild(row);
      }
      if (view.choices.length) {
        card.appendChild(el("h3", undefined, "Earlier choices"));
        const list = el("ul");
        for (const one of view.choices)
          list.appendChild(
            el(
              "li",
              undefined,
              `${new Date(one.made_at).toLocaleString()}: ${one.reporting ? "on" : "off"}, by ${one.source === "configuration" ? "the configuration" : one.own ? "an administrator of your organisation" : "an administrator of another organisation here"}.`,
            ),
          );
        card.appendChild(list);
      }
      if (view.reports.length) {
        card.appendChild(el("h3", undefined, "Latest reports"));
        const list = el("ul");
        for (const one of view.reports) {
          const when = one.sent_at
            ? `Sent ${new Date(one.sent_at).toLocaleString()}.`
            : one.cleared_at
              ? "Never sent, because reports were switched off."
              : "Waits to be sent.";
          list.appendChild(
            el("li", undefined, `${contents(one.report)} ${when}`),
          );
        }
        card.appendChild(list);
      }
    });
  }

  render();
  void look();
  return () => work.close();
}
