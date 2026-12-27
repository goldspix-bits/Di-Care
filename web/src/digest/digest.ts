import { REASONS as BILLING_REASONS } from "../billing/contract.js";
import { REASONS as CASE_REASONS } from "../counts/contract.js";
import type {
  CountView,
  Digest,
  DigestEntry,
  DigestList,
  MetricSession,
  MetricSessionPage,
  MetricValue,
  VarianceCase,
} from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode, plain, refusal } from "../shell/words.js";
import { METRICS, money, share, SOURCES, workload } from "./contract.js";

export type DigestOperations = {
  // The report that the address names.
  linked: string | null;
  // Keeps the address on the report that is open.
  link: (digest_id: string | null) => void;
  // Told which report is on screen, and when none is any more.
  shown?: (digest_id: string | null) => void;
  listDigests: () => Promise<DigestList>;
  readDigest: (input: { digest_id: string }) => Promise<Digest>;
  readPdf: (input: { digest_id: string }) => Promise<Blob>;
  savePdf: (file: Blob, name: string) => void;
  readSessions: (input: {
    run_id: string;
    metric: MetricValue["metric"];
    cursor: string | null;
    limit: number;
  }) => Promise<MetricSessionPage>;
  readCount: (input: { count_id: string }) => Promise<CountView>;
};

const REFUSALS = {
  not_found:
    "This report is not in your inbox here. It may belong to another site, or your access has ended.",
};
type Evidence =
  | { name: string; title: string; sessions: MetricSession[] }
  | { name: string; title: string; count: CountView; case_id: string };

/**
 * The inbox of weekly reports.
 *
 * Every report, document and piece of evidence is asked for again, so the server
 * decides each time. When it refuses, nothing that was shown before stays.
 */
export function mountDigests(
  root: HTMLElement,
  operations: DigestOperations,
): () => void {
  const work = createWork(root, {
    render: () => render(),
    look: () => look(),
    refusals: REFUSALS,
    me: "",
  });
  const { el, mark, button, part } = work;
  let listTurn = 0;
  let reportTurn = 0;
  let evidenceTurn = 0;
  let list: DigestEntry[] | null = null;
  let listProblem: string | null = null;
  let chosen: string | null = operations.linked;
  let report: Digest | null = null;
  let problem: string | null = null;
  let evidence: Evidence | null = null;
  let waiting: string | null = null;
  let saving = false;

  // Nothing of a report outlives the right to read it.
  function lose(error: unknown): void {
    reportTurn += 1;
    evidenceTurn += 1;
    report = null;
    evidence = null;
    waiting = null;
    saving = false;
    operations.shown?.(null);
    problem = refusal(error, REFUSALS) ?? "No connection to the server.";
    const { status } = (error ?? {}) as { status?: unknown };
    if (status === 401 || status === 403) {
      listTurn += 1;
      list = null;
      listProblem = problem;
    }
  }

  async function loadList(): Promise<void> {
    const turn = ++listTurn;
    try {
      const { digests } = await operations.listDigests();
      if (work.closed() || turn !== listTurn) return;
      list = digests;
      listProblem = null;
      if (!chosen && digests[0]) open(digests[0].digest_id);
    } catch (error) {
      if (work.closed() || turn !== listTurn) return;
      lose(error);
      list = null;
      listProblem = problem;
    }
    render();
  }

  async function loadReport(): Promise<void> {
    const turn = ++reportTurn;
    evidenceTurn += 1;
    const digest_id = chosen;
    report = null;
    operations.shown?.(null);
    problem = null;
    evidence = null;
    waiting = null;
    saving = false;
    render();
    if (!digest_id) return;
    try {
      const found = await operations.readDigest({ digest_id });
      if (work.closed() || turn !== reportTurn) return;
      report = found;
      operations.shown?.(digest_id);
    } catch (error) {
      if (work.closed() || turn !== reportTurn) return;
      lose(error);
    }
    render();
  }

  async function look(): Promise<void> {
    await Promise.all([loadList(), loadReport()]);
  }

  function open(digest_id: string): void {
    chosen = digest_id;
    operations.link(digest_id);
    void loadReport();
  }

  async function download(shown: Digest): Promise<void> {
    const turn = reportTurn;
    saving = true;
    render();
    try {
      const file = await operations.readPdf({ digest_id: shown.digest_id });
      if (work.closed() || turn !== reportTurn) return;
      saving = false;
      operations.savePdf(
        file,
        `monday-digest-${shown.week_start}-r${shown.revision}.pdf`,
      );
    } catch (error) {
      if (work.closed() || turn !== reportTurn) return;
      lose(error);
    }
    render();
  }

  async function explain(
    name: string,
    read: () => Promise<Evidence>,
  ): Promise<void> {
    const turn = ++evidenceTurn;
    evidence = null;
    waiting = name;
    render();
    try {
      const found = await read();
      if (work.closed() || turn !== evidenceTurn) return;
      evidence = found;
      waiting = null;
    } catch (error) {
      if (work.closed() || turn !== evidenceTurn) return;
      lose(error);
    }
    render();
    root.querySelector<HTMLElement>("[data-evidence]")?.focus();
  }
  function explainMetric(run_id: string, value: MetricValue): void {
    const { metric } = value;
    const name = `metric/${metric}`;
    void explain(name, async () => {
      const sessions: MetricSession[] = [];
      let cursor: string | null = null;
      do {
        const page = await operations.readSessions({
          run_id,
          metric,
          cursor,
          limit: 100,
        });
        sessions.push(...page.sessions);
        cursor = page.next_cursor;
      } while (cursor && !work.closed());
      return { name, title: METRICS[metric], sessions };
    });
  }
  function explainCase(found: VarianceCase): void {
    const name = `case/${found.case_id}`;
    void explain(name, async () => ({
      name,
      title: `${found.item_code}, lot ${found.lot_code}`,
      count: await operations.readCount(found),
      case_id: found.case_id,
    }));
  }
  function closeEvidence(name: string): void {
    evidence = null;
    render();
    // Back to the button that opened it.
    root.querySelector<HTMLElement>(`[data-explain="${name}"]`)?.focus();
  }

  const lines = (card: HTMLElement, texts: string[]): void => {
    const node = el("ul", "dc-work-list");
    for (const text of texts) node.appendChild(el("li", undefined, text));
    card.appendChild(node);
  };
  function alarm(card: HTMLElement, name: string, text: string): void {
    const node = el("p", "dc-work-note dc-work-bad", text);
    node.setAttribute("role", "alert");
    mark(node, name);
    card.appendChild(node);
  }
  function when(at: string | null, timeZone: string): string {
    return at === null
      ? "nothing recorded"
      : `${new Date(at).toLocaleString(undefined, { timeZone })} (${timeZone})`;
  }

  function drawInbox(): void {
    part("inbox", [list, listProblem, chosen], (card) => {
      card.appendChild(el("h2", undefined, "Weekly reports"));
      card.appendChild(button("Refresh", "refresh", "true", () => void look()));
      if (listProblem) return alarm(card, "list-problem", listProblem);
      if (!list) {
        card.appendChild(el("p", undefined, "Loading…"));
        return;
      }
      if (list.length === 0)
        card.appendChild(el("p", undefined, "No report was sent to you here."));
      const rows = el("ul", "dc-work-list");
      for (const found of list) {
        const item = el("li");
        const node = button("", "report", found.digest_id, () =>
          open(found.digest_id),
        );
        node.className = "dc-work-choice";
        node.setAttribute("aria-pressed", String(found.digest_id === chosen));
        node.appendChild(
          el(
            "strong",
            undefined,
            `Week of ${found.week_start}, revision ${found.revision}`,
          ),
        );
        node.appendChild(
          el(
            "div",
            undefined,
            [
              found.superseded ? "Replaced by a newer revision" : "Latest",
              found.freshness === "stale" ? "a source is out of date" : "",
            ]
              .filter(Boolean)
              .join(", ") + ".",
          ),
        );
        item.appendChild(node);
        rows.appendChild(item);
      }
      card.appendChild(rows);
    });
  }

  function drawReport(): void {
    // A newer revision may be in the list although this one was opened by a link.
    const newer = report?.superseded
      ? list?.find(
          (one) => one.week_start === report!.week_start && !one.superseded,
        )
      : undefined;
    part(
      "report",
      [chosen, report, problem, saving, newer?.digest_id],
      (card) => {
        card.appendChild(el("h2", undefined, "Report"));
        if (problem) return alarm(card, "report-problem", problem);
        if (!report) {
          card.appendChild(
            el("p", undefined, chosen ? "Loading…" : "Choose a report."),
          );
          return;
        }
        const shown = report;
        const { summary, queue, sources } = shown.content;
        const { run, billing, timezone } = summary;
        const title = el(
          "p",
          undefined,
          `${summary.site_code}, ${run.week_start} to ${run.week_end}. Revision ${shown.revision}${shown.reason ? `, ${fromCode(shown.reason).toLowerCase()}` : ""}. Made ${when(queue.as_of, timezone)}.`,
        );
        mark(title, "report-open", shown.digest_id);
        card.appendChild(title);
        const late = sources.filter((source) => source.stale);
        if (late.length > 0)
          alarm(
            card,
            "stale",
            `Out of date: ${late.map((source) => SOURCES[source.kind]).join(", ")}. Figures that depend on these sources may be incomplete.`,
          );
        if (shown.superseded) {
          alarm(card, "superseded", "A newer revision of this week exists.");
          if (newer)
            card.appendChild(
              button("Open the newer revision", "newer", newer.digest_id, () =>
                open(newer.digest_id),
              ),
            );
        }
        if (!run.week_complete)
          alarm(
            card,
            "incomplete",
            "The week was not over at that time. Figures may change.",
          );
        if (run.unresolved_sessions > 0)
          alarm(
            card,
            "unresolved",
            `Sessions without a recorded outcome: ${run.unresolved_sessions}.`,
          );
        card.appendChild(
          button(
            saving ? "Fetching the PDF…" : "Download as PDF",
            "pdf",
            shown.digest_id,
            () => void download(shown),
            saving,
          ),
        );

        card.appendChild(
          el("h3", undefined, "Dialyzer scans in delivered sessions"),
        );
        for (const value of run.values) {
          const item = el("div", "dc-work-item");
          mark(item, "metric", value.metric);
          item.appendChild(el("strong", undefined, METRICS[value.metric]));
          item.appendChild(el("p", undefined, share(value)));
          if (value.denominator)
            item.appendChild(
              button(
                `Show sessions: ${METRICS[value.metric]}`,
                "explain",
                `metric/${value.metric}`,
                () => explainMetric(run.run_id, value),
              ),
            );
          card.appendChild(item);
        }

        card.appendChild(
          el("h3", undefined, "Stock count differences open at that time"),
        );
        lines(card, [
          `Open: ${summary.outstanding}`,
          `From counts in this week: ${summary.opened_in_week}`,
          `Past due: ${summary.past_due}`,
          `Without a known cost: ${summary.without_cost}`,
          ...summary.exposure.map(
            (total) =>
              `Estimated exposure: ${money(total.minor, total.currency)}`,
          ),
        ]);
        for (const found of summary.cases) {
          const item = el("div", "dc-work-item");
          mark(item, "case", found.lot_code);
          item.appendChild(
            el(
              "strong",
              undefined,
              `${found.item_code}, lot ${found.lot_code}: ${plain(found.delta)} ${found.base_unit}`,
            ),
          );
          item.appendChild(
            el(
              "p",
              undefined,
              `Estimated ${money(found.exposure_minor, found.currency)}. ${found.reasons.map((reason) => CASE_REASONS[reason]).join(". ")}. Due ${when(found.due_at, timezone)}.`,
            ),
          );
          item.appendChild(
            button(
              `Show count: lot ${found.lot_code}`,
              "explain",
              `case/${found.case_id}`,
              () => explainCase(found),
            ),
          );
          card.appendChild(item);
        }

        card.appendChild(
          el("h3", undefined, "Billing for sessions in this week"),
        );
        lines(
          card,
          billing.last_compared === null
            ? ["No billing comparison was recorded before that time."]
            : [
                `Matched: ${billing.week.matched}`,
                `Waiting for an invoice: ${billing.week.pending}`,
                `Invoice overdue: ${billing.week.overdue}`,
                `Different from the delivered session: ${billing.week.mismatch}`,
                `Could not be compared: ${billing.week.unavailable}`,
              ],
        );
        if (billing.not_compared > 0)
          card.appendChild(
            el(
              "p",
              undefined,
              `Delivered but not compared yet: ${billing.not_compared}.`,
            ),
          );
        if (billing.items.length > 0)
          card.appendChild(
            el(
              "h3",
              undefined,
              "Billing to review at that time, from any week",
            ),
          );
        for (const item of billing.items)
          card.appendChild(
            el(
              "p",
              "dc-work-item",
              `Booking ${item.source_booking_id}, ${item.delivered_on ? `delivered ${item.delivered_on}` : `booked for ${item.booked_date}`}: ${item.state === "overdue" ? `invoice was due ${item.due_on ?? "earlier"}.` : item.reasons.map((reason) => BILLING_REASONS[reason]).join(" ")} Expected ${item.reasons.includes("not_delivered") ? "no charge" : money(item.expected_amount_minor, item.expected_currency)}. Invoiced ${money(item.invoiced_amount_minor, item.invoiced_currency)}.`,
            ),
          );

        card.appendChild(
          el("h3", undefined, "Waiting for somebody at that time"),
        );
        lines(card, [
          `Readings missing: ${queue.missing_readings.length}`,
          `Machine loops on hold: ${queue.held_loops.length}`,
          `Handover tasks: ${workload(queue.handover_tasks)}`,
          `Follow-ups: ${workload(queue.follow_ups)}`,
          `Lost sessions without a follow-up: ${queue.unassigned_sessions}`,
          `Stock corrections waiting for a decision: ${queue.stock_decisions}`,
          `Expenses waiting for a decision: ${queue.expense_decisions}`,
        ]);
        card.appendChild(el("h3", undefined, "Last record of each source"));
        lines(
          card,
          sources.map(
            (source) =>
              `${SOURCES[source.kind]}: ${when(source.last_recorded_at, timezone)}${source.stale ? ", out of date" : ""}`,
          ),
        );
        card.appendChild(
          el("p", "dc-work-small", `SHA-256 ${shown.content_hash}`),
        );
      },
    );
  }

  function drawEvidence(): void {
    part("evidence", [evidence, waiting], (card) => {
      if (waiting) {
        const node = el("p", undefined, "Loading the evidence…");
        node.setAttribute("role", "status");
        card.appendChild(node);
        return;
      }
      if (!evidence) return;
      const shown = evidence;
      const title = el("h2", undefined, `Evidence: ${shown.title}`);
      title.tabIndex = -1;
      mark(title, "evidence", shown.name);
      card.appendChild(title);
      if ("sessions" in shown) {
        const rows = el("ul", "dc-work-list");
        for (const session of shown.sessions) {
          const item = el(
            "li",
            "dc-work-item",
            `${session.source_booking_id}, delivered ${session.delivered_on}. ${session.captures.length === 0 ? "No dialyzer recorded" : session.captures.map((how) => (how === "barcode" ? "Scanned" : "Typed in")).join(", ")}. ${session.counted ? "Counted in this figure" : "Not counted in this figure"}.`,
          );
          mark(
            item,
            "session",
            `${session.source_booking_id}/${session.counted ? "counted" : "other"}`,
          );
          rows.appendChild(item);
        }
        card.appendChild(rows);
      } else {
        for (const line of shown.count.lines.filter(
          (one) => one.case_id === shown.case_id,
        )) {
          const item = el(
            "p",
            "dc-work-item",
            `Records said ${plain(line.expected)}, counted ${plain(line.observed)}, difference ${plain(line.delta)} ${line.base_unit}.${line.late_movements > 0 ? ` ${line.late_movements} movements from before the count arrived later.` : ""}`,
          );
          mark(item, "line", line.lot_code);
          card.appendChild(item);
        }
      }
      card.appendChild(
        button("Close the evidence", "close-evidence", "true", () =>
          closeEvidence(shown.name),
        ),
      );
    });
  }

  function render(): void {
    if (work.closed()) return;
    drawInbox();
    drawEvidence();
    drawReport();
  }

  work.add("inbox", "dc-work-card");
  work.add("evidence");
  work.add("report", "dc-work-card");
  render();
  void look();
  return work.close;
}
