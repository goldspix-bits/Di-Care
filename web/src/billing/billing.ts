import { formatAmountOrUnknown, formatBillingError } from "./contract.js";
import type {
  BillingOperations,
  Review,
  ReviewDetail,
  ReviewStateFilter,
} from "./types.ts";

const BILLING_STYLES = `
.dc-bil {
  --dc-bg: #f4f7f9;
  --dc-surface: #ffffff;
  --dc-border: #d5dde5;
  --dc-text: #14212e;
  --dc-muted: #526375;
  --dc-accent: #0b5cab;
  --dc-ok-bg: #e6f4ea;
  --dc-ok-fg: #137333;
  --dc-warn-bg: #fef7e0;
  --dc-warn-fg: #8c5a00;
  --dc-err-bg: #fce8e6;
  --dc-err-fg: #a50e0e;
  --dc-info-bg: #e8f0fe;
  --dc-info-fg: #174ea6;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-bil *, .dc-bil *::before, .dc-bil *::after { box-sizing: border-box; }
.dc-bil-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-bil-grid {
    grid-template-columns: minmax(380px, 1.05fr) minmax(380px, 0.95fr);
    align-items: start;
  }
}
.dc-bil-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-bil-card h2, .dc-bil-card h3 { margin: 0 0 12px 0; font-size: 1rem; font-weight: 650; }
.dc-bil-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.dc-bil-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(95px, 1fr));
  gap: 8px;
  margin: 10px 0;
}
.dc-bil-stat {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: #fafbfc;
}
.dc-bil-stat-label { display: block; font-size: 0.74rem; color: var(--dc-muted); }
.dc-bil-stat-value { display: block; font-size: 1.1rem; font-weight: 700; }
.dc-bil-btn {
  appearance: none;
  border: 1px solid var(--dc-border);
  background: var(--dc-surface);
  color: var(--dc-text);
  border-radius: 8px;
  padding: 8px 14px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
}
.dc-bil-btn-primary { background: var(--dc-accent); border-color: var(--dc-accent); color: #fff; }
.dc-bil-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-bil-btn:focus-visible, .dc-bil-item-btn:focus-visible, select:focus-visible, input:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-bil-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 600;
  margin-right: 4px;
}
.dc-bil-state-matched { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-bil-state-pending { background: #eceff1; color: #37474f; }
.dc-bil-state-overdue, .dc-bil-state-unavailable { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-bil-state-mismatch { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-bil-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
  border: 1px solid var(--dc-border);
  background: #fafbfc;
}
.dc-bil-banner-info { background: var(--dc-info-bg); color: var(--dc-info-fg); border-color: #c6dafc; }
.dc-bil-banner-err { background: var(--dc-err-bg); color: var(--dc-err-fg); border-color: #f5c2c7; }
.dc-bil-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border-color: #b7dfbf; }
.dc-bil-list { list-style: none; padding: 0; margin: 8px 0 0 0; display: flex; flex-direction: column; gap: 8px; }
.dc-bil-item-btn {
  width: 100%;
  text-align: left;
  border: 1px solid var(--dc-border);
  background: #fff;
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.dc-bil-item-btn[aria-selected="true"] { border-color: var(--dc-accent); background: #f0f6fc; }
.dc-bil-kv {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 6px 12px;
  font-size: 0.88rem;
  margin: 8px 0;
}
.dc-bil-kv dt { color: var(--dc-muted); }
.dc-bil-kv dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; }
.dc-bil input[type="date"], .dc-bil select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 0.9rem;
  background: #fff;
  color: var(--dc-text);
}
`;

function defaultKeyGen(): () => string {
  let seq = 0;
  return () => {
    seq += 1;
    if (
      typeof globalThis.crypto !== "undefined" &&
      typeof globalThis.crypto.randomUUID === "function"
    ) {
      return globalThis.crypto.randomUUID();
    }
    return `00000000-0000-4000-8000-${String(seq).padStart(12, "0")}`;
  };
}

type BillingState = {
  filter: ReviewStateFilter;
  compareDate: string;
  counts: Record<string, number>;
  reviews: Review[];
  selectedSessionId: string | null;
  detail: ReviewDetail | null;
  error: string | null;
  notice: string | null;
  busy: boolean;
};

export function mountBilling(
  root: HTMLElement,
  operations: BillingOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;
  const nextKey = operations.createIdempotencyKey ?? defaultKeyGen();
  const nowIso = operations.now ?? (() => new Date().toISOString());

  let disposed = false;
  let seq = 0;

  const state: BillingState = {
    filter: "",
    compareDate: nowIso().slice(0, 10),
    counts: {},
    reviews: [],
    selectedSessionId: null,
    detail: null,
    error: null,
    notice: null,
    busy: false,
  };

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

  async function refreshReviews(): Promise<void> {
    if (disposed) return;
    const mySeq = ++seq;
    state.busy = true;
    state.error = null;
    render();
    try {
      const collected: Review[] = [];
      let counts: Record<string, number> = {};
      let cursor: string | null = null;
      do {
        const page = await operations.readBillingReviews({
          state: state.filter || null,
          cursor,
          limit: 100,
        });
        if (disposed || mySeq !== seq) return;
        counts = page.counts;
        collected.push(...page.reviews);
        cursor = page.next_cursor;
      } while (cursor);
      state.busy = false;
      state.counts = counts;
      state.reviews = collected;
      render();
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      state.error = formatBillingError(err).message;
      render();
    }
  }

  async function openDetail(sessionId: string): Promise<void> {
    if (disposed) return;
    state.selectedSessionId = sessionId;
    state.error = null;
    render();
    try {
      const detail = await operations.readBillingReview({
        session_id: sessionId,
      });
      if (disposed) return;
      state.detail = detail;
      render();
    } catch (err) {
      if (disposed) return;
      state.error = formatBillingError(err).message;
      render();
    }
  }

  async function runCompareDay(): Promise<void> {
    if (disposed || !operations.canCompare || !operations.compareDay) return;
    state.busy = true;
    state.error = null;
    state.notice = null;
    render();
    try {
      await operations.compareDay({
        key: nextKey(),
        service_date: state.compareDate,
        occurred_at: nowIso(),
      });
      if (disposed) return;
      state.busy = false;
      state.notice = `Compared booked day ${state.compareDate}.`;
      await refreshReviews();
    } catch (err) {
      if (disposed) return;
      state.busy = false;
      state.error = formatBillingError(err).message;
      render();
    }
  }

  function buildQueueCard(): HTMLElement {
    const card = el("section", "dc-bil-card");
    card.appendChild(el("h2", undefined, "Service Billing Reviews (F2)"));
    if (state.error) {
      const err = el("div", "dc-bil-banner dc-bil-banner-err", state.error);
      err.setAttribute("role", "alert");
      card.appendChild(err);
    }
    if (state.notice) {
      card.appendChild(
        el("div", "dc-bil-banner dc-bil-banner-ok", state.notice),
      );
    }

    const controls = el("div", "dc-bil-row");
    const fSelect = el("select");
    fSelect.setAttribute("data-billing-filter", "true");
    for (const [val, label] of [
      ["", "Needing attention"],
      ["mismatch", "Mismatch"],
      ["overdue", "Overdue"],
      ["pending", "Pending"],
      ["unavailable", "Unavailable"],
      ["matched", "Matched"],
    ] as const) {
      const opt = el("option", undefined, label);
      opt.value = val;
      if (val === state.filter) opt.selected = true;
      fSelect.appendChild(opt);
    }
    fSelect.addEventListener(
      "change",
      () => {
        state.filter = fSelect.value as ReviewStateFilter;
        void refreshReviews();
      },
      { signal },
    );
    controls.appendChild(fSelect);

    const dateInput = el("input");
    dateInput.type = "date";
    dateInput.value = state.compareDate;
    dateInput.disabled = !operations.canCompare;
    dateInput.addEventListener(
      "change",
      () => (state.compareDate = dateInput.value),
      { signal },
    );
    controls.appendChild(dateInput);

    const cmpBtn = el("button", "dc-bil-btn dc-bil-btn-primary", "Compare day");
    cmpBtn.type = "button";
    cmpBtn.setAttribute("data-billing-compare", "true");
    cmpBtn.disabled = !operations.canCompare || state.busy;
    cmpBtn.addEventListener("click", () => void runCompareDay(), { signal });
    controls.appendChild(cmpBtn);
    card.appendChild(controls);

    if (Object.keys(state.counts).length > 0) {
      const stats = el("div", "dc-bil-stats");
      for (const [k, v] of Object.entries(state.counts)) {
        const s = el("div", "dc-bil-stat");
        s.appendChild(el("span", "dc-bil-stat-label", k));
        s.appendChild(el("span", "dc-bil-stat-value", String(v)));
        stats.appendChild(s);
      }
      card.appendChild(stats);
    }

    if (state.reviews.length === 0) {
      card.appendChild(
        el("p", undefined, "No billing reviews match this filter."),
      );
      return card;
    }

    const ul = el("ul", "dc-bil-list");
    for (const r of state.reviews) {
      const li = el("li");
      const btn = el("button", "dc-bil-item-btn");
      btn.type = "button";
      btn.setAttribute("data-review-session-id", r.session_id);
      btn.setAttribute(
        "aria-selected",
        r.session_id === state.selectedSessionId ? "true" : "false",
      );
      const top = el("div");
      top.appendChild(
        el("span", `dc-bil-badge dc-bil-state-${r.state}`, r.state),
      );
      top.appendChild(
        el("strong", undefined, `${r.source_booking_id} · ${r.booked_service}`),
      );
      btn.appendChild(top);
      btn.appendChild(
        el(
          "div",
          undefined,
          `Expected: ${formatAmountOrUnknown(r.expected_amount_minor, r.expected_currency)} · Invoice: ${formatAmountOrUnknown(r.invoice?.amount_minor ?? null, r.invoice?.currency ?? null)}`,
        ),
      );
      if (r.reasons.length > 0) {
        btn.appendChild(
          el("div", undefined, `Reasons: ${r.reasons.join(", ")}`),
        );
      }
      btn.addEventListener("click", () => void openDetail(r.session_id), {
        signal,
      });
      li.appendChild(btn);
      ul.appendChild(li);
    }
    card.appendChild(ul);
    return card;
  }

  function buildDrawerCard(): HTMLElement {
    const card = el("section", "dc-bil-card");
    card.setAttribute("data-billing-drawer", "true");
    card.appendChild(el("h2", undefined, "Service Discrepancy Drawer"));

    if (!state.detail) {
      card.appendChild(
        el(
          "p",
          undefined,
          "Select a review to inspect expected vs invoice amounts, informational notes, and revision history.",
        ),
      );
      return card;
    }

    const { review: r, invoices, history } = state.detail;
    const dl = el("dl", "dc-bil-kv");
    for (const [k, v] of [
      ["Booking ID", r.source_booking_id],
      ["Session ID", r.session_id],
      ["State", `${r.state} (rev ${r.revision})`],
      ["Booked / Delivered", `${r.booked_date} / ${r.delivered_on ?? "—"}`],
      ["Ownership", r.ownership ?? "Unknown"],
      [
        "Expected amount",
        formatAmountOrUnknown(r.expected_amount_minor, r.expected_currency),
      ],
      [
        "Invoice amount",
        formatAmountOrUnknown(
          r.invoice?.amount_minor ?? null,
          r.invoice?.currency ?? null,
        ),
      ],
      ["Reasons", r.reasons.join(", ") || "none"],
    ]) {
      dl.appendChild(el("dt", undefined, k));
      dl.appendChild(el("dd", undefined, v));
    }
    card.appendChild(dl);

    if (r.notes.length > 0) {
      const note = el(
        "div",
        "dc-bil-banner dc-bil-banner-info",
        `Info note (not an error): ${r.notes.join(", ")}`,
      );
      note.setAttribute("data-billing-notes", r.notes.join(","));
      card.appendChild(note);
    }

    card.appendChild(
      el("h3", undefined, `Invoice Revisions (${invoices.length})`),
    );
    const invList = el("ul", "dc-bil-list");
    for (const inv of invoices) {
      invList.appendChild(
        el(
          "li",
          "dc-bil-banner",
          `Rev ${inv.revision} · ${inv.source}/${inv.line_ref} · ${inv.code} · ${formatAmountOrUnknown(inv.amount_minor, inv.currency)} · ${inv.ownership ?? "Unknown"}`,
        ),
      );
    }
    card.appendChild(invList);

    card.appendChild(
      el("h3", undefined, `Comparison History (${history.length})`),
    );
    const histList = el("ul", "dc-bil-list");
    for (const h of history) {
      histList.appendChild(
        el(
          "li",
          "dc-bil-banner",
          `Rev ${h.revision} · ${h.state} · ${h.reasons.join(", ") || "none"} · ${h.compared_at}`,
        ),
      );
    }
    card.appendChild(histList);

    return card;
  }

  function render(): void {
    if (disposed) return;
    const style = el("style", undefined, BILLING_STYLES);
    const shell = el("div", "dc-bil");
    const grid = el("div", "dc-bil-grid");
    grid.appendChild(buildQueueCard());
    grid.appendChild(buildDrawerCard());
    shell.appendChild(grid);
    root.replaceChildren(style, shell);
  }

  render();
  void refreshReviews();

  return () => {
    if (disposed) return;
    disposed = true;
    seq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
