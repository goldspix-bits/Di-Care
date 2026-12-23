import {
  formatAmountOrUnknown,
  formatMetricValue,
  formatMinorEstimate,
  formatSummaryError,
} from "./contract.js";
import type { SummaryOperations, SummaryResult } from "./types.ts";

const SUMMARY_STYLES = `
.dc-sum {
  --dc-bg: #f4f7f9;
  --dc-surface: #ffffff;
  --dc-border: #d5dde5;
  --dc-text: #14212e;
  --dc-muted: #526375;
  --dc-accent: #0b5cab;
  --dc-warn-bg: #fef7e0;
  --dc-warn-fg: #8c5a00;
  --dc-err-bg: #fce8e6;
  --dc-err-fg: #a50e0e;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-sum *, .dc-sum *::before, .dc-sum *::after { box-sizing: border-box; }
.dc-sum-wrap { max-width: 1120px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.dc-sum-card { background: var(--dc-surface); border: 1px solid var(--dc-border); border-radius: 10px; padding: 16px; }
.dc-sum-card h2, .dc-sum-card h3 { margin: 0 0 10px 0; font-size: 1rem; font-weight: 650; }
.dc-sum-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.dc-sum-stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 8px; margin: 10px 0; }
.dc-sum-stat { border: 1px solid var(--dc-border); border-radius: 8px; padding: 10px; background: #fafbfc; }
.dc-sum-stat-label { display: block; font-size: 0.76rem; color: var(--dc-muted); }
.dc-sum-stat-value { display: block; font-size: 1.15rem; font-weight: 700; }
.dc-sum-banner { border-radius: 8px; padding: 10px 12px; margin: 8px 0; font-size: 0.9rem; border: 1px solid var(--dc-border); background: #fafbfc; }
.dc-sum-banner-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); border-color: #f3d78a; }
.dc-sum-banner-err { background: var(--dc-err-bg); color: var(--dc-err-fg); border-color: #f5c2c7; }
.dc-sum-btn { appearance: none; border: 1px solid var(--dc-border); background: #fff; color: var(--dc-text); border-radius: 8px; padding: 8px 14px; font-size: 0.9rem; font-weight: 600; cursor: pointer; }
.dc-sum-btn-primary { background: var(--dc-accent); border-color: var(--dc-accent); color: #fff; }
.dc-sum-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-sum-kv { display: grid; grid-template-columns: 140px minmax(0, 1fr); gap: 6px 12px; font-size: 0.88rem; margin: 8px 0; }
.dc-sum-kv dt { color: var(--dc-muted); }
.dc-sum-kv dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; word-break: break-all; }
.dc-sum-list { list-style: none; padding: 0; margin: 8px 0 0 0; display: flex; flex-direction: column; gap: 8px; }
.dc-sum input[type="date"] { border: 1px solid var(--dc-border); border-radius: 8px; padding: 6px 10px; font-size: 0.9rem; }
`;

export function mountSummary(
  root: HTMLElement,
  operations: SummaryOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;

  let disposed = false;
  let seq = 0;

  let weekStart =
    operations.initialWeekStart ?? new Date().toISOString().slice(0, 10);
  let data: SummaryResult | null = null;
  let error: string | null = null;
  let busy = false;
  let pdfStatus: string | null = null;

  function el<K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className?: string,
    text?: string,
  ): HTMLElementTagNameMap[K] {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function loadWeek(): Promise<void> {
    if (disposed) return;
    const mySeq = ++seq;
    busy = true;
    error = null;
    pdfStatus = null;
    render();
    try {
      const run = await operations.readMetricWeek({ week_start: weekStart });
      if (disposed || mySeq !== seq) return;
      const result = await operations.readSummary({ run_id: run.run_id });
      if (disposed || mySeq !== seq) return;
      busy = false;
      data = result;
      render();
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      busy = false;
      data = null;
      error = formatSummaryError(err);
      render();
    }
  }

  async function downloadPdf(): Promise<void> {
    if (disposed || !data) return;
    try {
      const blob = await operations.readSummaryPdf({
        run_id: data.summary.run.run_id,
      });
      if (disposed) return;
      pdfStatus = `PDF ready (${blob.size} bytes; digest ${data.digest.slice(0, 12)}…)`;
      render();
    } catch (err) {
      if (disposed) return;
      error = formatSummaryError(err);
      render();
    }
  }

  function render(): void {
    if (disposed) return;
    const style = el("style", undefined, SUMMARY_STYLES);
    const wrap = el("div", "dc-sum-wrap");

    const top = el("section", "dc-sum-card");
    top.appendChild(el("h2", undefined, "Centre Summary & PDF (F5a)"));
    const controls = el("div", "dc-sum-row");
    const dateInput = el("input");
    dateInput.type = "date";
    dateInput.value = weekStart;
    dateInput.setAttribute("data-summary-week", "true");
    dateInput.addEventListener("change", () => (weekStart = dateInput.value), {
      signal,
    });
    controls.appendChild(dateInput);
    const loadBtn = el(
      "button",
      "dc-sum-btn dc-sum-btn-primary",
      busy ? "Loading…" : "Load summary",
    );
    loadBtn.type = "button";
    loadBtn.disabled = busy;
    loadBtn.addEventListener("click", () => void loadWeek(), { signal });
    controls.appendChild(loadBtn);

    const pdfBtn = el("button", "dc-sum-btn", "Download PDF");
    pdfBtn.type = "button";
    pdfBtn.setAttribute("data-summary-pdf", "true");
    pdfBtn.disabled = !data || busy;
    pdfBtn.addEventListener("click", () => void downloadPdf(), { signal });
    controls.appendChild(pdfBtn);
    top.appendChild(controls);

    if (error) {
      const errEl = el("div", "dc-sum-banner dc-sum-banner-err", error);
      errEl.setAttribute("role", "alert");
      top.appendChild(errEl);
    }
    if (pdfStatus) {
      const okEl = el("div", "dc-sum-banner", pdfStatus);
      okEl.setAttribute("data-summary-pdf-status", "true");
      top.appendChild(okEl);
    }
    wrap.appendChild(top);

    if (data) {
      const s = data.summary;
      const card = el("section", "dc-sum-card");
      card.setAttribute("data-summary-content", "true");
      card.appendChild(
        el(
          "h3",
          undefined,
          `${s.site_code} · ${s.run.week_start} to ${s.run.week_end} (${s.timezone})`,
        ),
      );
      if (!s.run.week_complete) {
        const stale = el(
          "div",
          "dc-sum-banner dc-sum-banner-warn",
          `Week incomplete at cutoff — ${s.run.unresolved_sessions} unresolved session(s).`,
        );
        stale.setAttribute("data-summary-incomplete", "true");
        card.appendChild(stale);
      }
      const dl = el("dl", "dc-sum-kv");
      for (const [k, v] of [
        ["Digest (SHA-256)", data.digest],
        ["Cutoff", s.run.cutoff],
        ["Definition version", String(s.run.definition_version)],
      ]) {
        dl.appendChild(el("dt", undefined, k));
        dl.appendChild(el("dd", undefined, v));
      }
      card.appendChild(dl);

      const stats = el("div", "dc-sum-stats");
      for (const [label, val] of [
        ["Opened in week", s.opened_in_week],
        ["Outstanding", s.outstanding],
        ["Past due at cutoff", s.past_due],
        ["Without cost", s.without_cost],
      ] as const) {
        const st = el("div", "dc-sum-stat");
        st.appendChild(el("span", "dc-sum-stat-label", label));
        st.appendChild(el("span", "dc-sum-stat-value", String(val)));
        stats.appendChild(st);
      }
      card.appendChild(stats);

      card.appendChild(el("h3", undefined, "Scan Coverage Metrics"));
      const mList = el("ul", "dc-sum-list");
      for (const m of s.run.values) {
        mList.appendChild(
          el("li", "dc-sum-banner", `${m.metric}: ${formatMetricValue(m)}`),
        );
      }
      card.appendChild(mList);

      card.appendChild(el("h3", undefined, "Estimated Exposure by Currency"));
      const eList = el("ul", "dc-sum-list");
      for (const ex of s.exposure) {
        eList.appendChild(
          el("li", "dc-sum-banner", formatMinorEstimate(ex.minor, ex.currency)),
        );
      }
      card.appendChild(eList);

      const bil = s.billing;
      card.appendChild(el("h3", undefined, "Billing Results"));
      const bStats = el("div", "dc-sum-stats");
      for (const [label, val] of [
        ["Matched", bil.week.matched],
        ["Pending", bil.week.pending],
        ["Overdue", bil.week.overdue],
        ["Mismatch", bil.week.mismatch],
        ["Unavailable", bil.week.unavailable],
        ["Not compared", bil.not_compared],
        ["Outstanding", bil.outstanding],
      ] as const) {
        const st = el("div", "dc-sum-stat");
        st.appendChild(el("span", "dc-sum-stat-label", label));
        st.appendChild(el("span", "dc-sum-stat-value", String(val)));
        bStats.appendChild(st);
      }
      card.appendChild(bStats);
      if (bil.last_compared) {
        card.appendChild(
          el("div", "dc-sum-banner", `Last compared: ${bil.last_compared}`),
        );
      }
      if (bil.items.length > 0) {
        const bList = el("ul", "dc-sum-list");
        for (const item of bil.items) {
          bList.appendChild(
            el(
              "li",
              "dc-sum-banner",
              `${item.source_booking_id} · ${item.state} · Expected: ${formatAmountOrUnknown(item.expected_amount_minor, item.expected_currency)} · Invoiced: ${formatAmountOrUnknown(item.invoiced_amount_minor, item.invoiced_currency)} · Reasons: ${item.reasons.join(", ") || "none"}`,
            ),
          );
        }
        card.appendChild(bList);
      }

      wrap.appendChild(card);
    }

    const shell = el("div", "dc-sum");
    shell.appendChild(wrap);
    root.replaceChildren(style, shell);
  }

  render();
  void loadWeek();

  return () => {
    if (disposed) return;
    disposed = true;
    seq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
