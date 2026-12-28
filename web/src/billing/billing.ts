import { localDate } from "../roster/roster.js";
import { keepFocus } from "../shell/focus.js";
import {
  formatAmountOrUnknown,
  formatBillingError,
  NOTES,
  REPLACED,
  REASONS,
  STATES,
} from "./contract.js";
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
    grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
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
.dc-bil-stack { display: grid; gap: 16px; }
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
  white-space: nowrap;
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
  color: var(--dc-text);
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.dc-bil-item-btn[aria-pressed="true"] { border-color: var(--dc-accent); background: #f0f6fc; }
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

type Comparison = { key: string; service_date: string; occurred_at: string };

type BillingState = {
  filter: ReviewStateFilter;
  compareDate: string;
  // Null until the chosen filter has loaded. Other rows are never shown for it.
  loaded: { counts: Record<string, number>; reviews: Review[] } | null;
  selected: string | null;
  detail: ReviewDetail | null;
  listError: string | null;
  detailError: string | null;
  compareError: string | null;
  notice: string | null;
  loading: boolean;
  comparing: boolean;
  // Sent, but without an answer. Only the identical request may follow.
  unanswered: Comparison | null;
};

export function mountBilling(
  root: HTMLElement,
  operations: BillingOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;
  const nextKey =
    operations.createIdempotencyKey ?? (() => globalThis.crypto.randomUUID());
  const nowIso = operations.now ?? (() => new Date().toISOString());
  const focusKept = keepFocus(root);
  let disposed = false;
  let turns = 0;

  const state: BillingState = {
    filter: "",
    compareDate: operations.initialServiceDate ?? localDate(new Date()),
    loaded: null,
    selected: null,
    detail: null,
    listError: null,
    detailError: null,
    compareError: null,
    notice: null,
    loading: false,
    comparing: false,
    unanswered: null,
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

  function button(
    text: string,
    name: string,
    action: () => void,
    primary = false,
  ): HTMLButtonElement {
    const node = el(
      "button",
      primary ? "dc-bil-btn dc-bil-btn-primary" : "dc-bil-btn",
      text,
    );
    node.type = "button";
    node.setAttribute(`data-${name}`, "true");
    node.addEventListener("click", action, { signal });
    return node;
  }

  function failure(text: string): HTMLElement {
    const node = el("div", "dc-bil-banner dc-bil-banner-err", text);
    node.setAttribute("role", "alert");
    node.setAttribute("data-billing-error", "true");
    return node;
  }

  async function readReviews(
    again = 2,
  ): Promise<NonNullable<BillingState["loaded"]>> {
    const reviews = new Map<string, Review>();
    let counts: Record<string, number> = {};
    let cursor: string | null = null;
    let pages = 0;
    do {
      const page = await operations.readBillingReviews({
        state: state.filter || null,
        cursor,
        limit: 100,
      });
      counts = page.counts;
      pages += 1;
      for (const review of page.reviews) reviews.set(review.session_id, review);
      cursor = page.next_cursor;
    } while (cursor && !disposed);
    // One page is one moment. Several fit together if they hold what was counted.
    const listed = [...reviews.values()];
    const fits = Object.entries(counts).every(
      ([name, count]) =>
        (state.filter ? name !== state.filter : name === "matched") ||
        listed.filter((one) => one.state === name).length === count,
    );
    if (pages > 1 && !fits && !disposed) {
      if (again) return readReviews(again - 1);
      throw { status: 409, detail: { code: "changed_while_read" } };
    }
    return { counts, reviews: [...reviews.values()] };
  }

  /** True if the queue and the open booking show two different moments. */
  function apart(
    loaded: BillingState["loaded"] = state.loaded,
    detail: BillingState["detail"] = state.detail,
  ): boolean {
    const open = detail?.review;
    const row = loaded?.reviews.find(
      (one) => one.session_id === open?.session_id,
    );
    if (!loaded || !open) return false;
    // A state can change at midnight, without a new comparison.
    if (row) return row.revision !== open.revision || row.state !== open.state;
    // It is not in the queue. Would it be, if both came from one moment?
    return state.filter
      ? open.state === state.filter
      : open.state !== "matched";
  }

  /**
   * Reads the queue and the open booking, and shows both answers at once. Until
   * then, both stay as they were, so they never show two different moments.
   */
  async function reload(again = 2): Promise<void> {
    const turn = ++turns;
    state.loading = true;
    state.listError = null;
    render();
    const [list, detail] = await Promise.allSettled([
      readReviews(),
      state.selected
        ? operations.readBillingReview({ session_id: state.selected })
        : null,
    ]);
    if (disposed || turn !== turns) return;
    const wrong = (answer: PromiseSettledResult<unknown>): string | null =>
      answer.status === "rejected"
        ? formatBillingError(answer.reason).message
        : null;
    const loaded = list.status === "fulfilled" ? list.value : null;
    const open = detail.status === "fulfilled" ? detail.value : null;
    // A comparison may have been saved between the two answers. What is on screen
    // stays until both fit.
    if (again && apart(loaded, open)) return reload(again - 1);
    state.loaded = loaded;
    state.listError = wrong(list);
    state.detail = open;
    state.detailError = wrong(detail);
    state.loading = false;
    if (apart()) {
      state.detail = null;
      state.detailError =
        "This booking changed while it was read. Refresh, and open it again.";
    }
    render();
  }

  async function loadDetail(session: string): Promise<void> {
    if (state.detail?.review.session_id !== session) state.detail = null;
    state.selected = session;
    state.detailError = null;
    // The queue may be on its way with a newer result, so both are read together.
    if (state.loading) return reload();
    const turn = ++turns;
    render();
    try {
      const detail = await operations.readBillingReview({
        session_id: session,
      });
      if (disposed || turn !== turns) return;
      if (apart(state.loaded, detail)) return reload();
      state.detail = detail;
    } catch (error) {
      if (disposed || turn !== turns) return;
      state.detail = null;
      state.detailError = formatBillingError(error).message;
    }
    render();
  }

  async function compare(): Promise<void> {
    if (!operations.compareDay || state.comparing) return;
    const request = state.unanswered ?? {
      key: nextKey(),
      service_date: state.compareDate,
      occurred_at: nowIso(),
    };
    state.unanswered = request;
    state.comparing = true;
    state.compareError = null;
    state.notice = null;
    render();
    try {
      await operations.compareDay(request);
      if (disposed) return;
      state.unanswered = null;
      state.notice = `Compared the bookings of ${request.service_date}.`;
      state.comparing = false;
      await reload();
    } catch (error) {
      if (disposed) return;
      const found = formatBillingError(error);
      if (found.retryable !== "same_key") state.unanswered = null;
      state.compareError = found.message;
      state.comparing = false;
      render();
    }
  }

  function amounts(review: Review): [string, string] {
    return [
      formatAmountOrUnknown(
        review.expected_amount_minor,
        review.expected_currency,
      ),
      review.invoice
        ? formatAmountOrUnknown(
            review.invoice.amount_minor,
            review.invoice.currency,
          )
        : // A comparison from before does not always name them. An undelivered session
          // is only in question if it has an invoice.
          review.reasons.includes("multiple_invoices") ||
            review.reasons.includes("not_delivered")
          ? "Several invoices"
          : "No invoice",
    ];
  }

  function stateBadge(value: Review["state"]): HTMLElement {
    const node = el(
      "span",
      `dc-bil-badge dc-bil-state-${value}`,
      STATES[value],
    );
    return node;
  }

  function queue(): HTMLElement {
    const card = el("section", "dc-bil-card");
    card.appendChild(el("h2", undefined, "Billing review"));
    if (state.listError) card.appendChild(failure(state.listError));

    const controls = el("div", "dc-bil-row");
    const label = el("label", undefined, "Show ");
    const filter = el("select");
    filter.setAttribute("data-billing-filter", "true");
    filter.setAttribute("aria-label", "Show reviews");
    for (const [value, text] of [
      ["", "Everything that needs attention"],
      ...Object.entries(STATES),
    ]) {
      const option = el("option", undefined, text);
      option.value = value;
      option.selected = value === state.filter;
      filter.appendChild(option);
    }
    filter.addEventListener(
      "change",
      () => {
        state.filter = filter.value as ReviewStateFilter;
        state.loaded = null;
        void reload();
      },
      { signal },
    );
    label.appendChild(filter);
    controls.appendChild(label);
    controls.appendChild(
      button("Refresh", "billing-refresh", () => void reload()),
    );
    card.appendChild(controls);
    if (state.loading && (state.loaded || state.detail)) {
      const node = el(
        "p",
        "dc-bil-banner dc-bil-banner-info",
        "Reading again. What you see is from before.",
      );
      node.setAttribute("role", "status");
      node.setAttribute("data-billing-reading", "true");
      card.appendChild(node);
    }

    if (!state.loaded) {
      if (state.loading) {
        const loading = el("p", undefined, "Loading…");
        loading.setAttribute("role", "status");
        card.appendChild(loading);
      }
      return card;
    }
    const { counts, reviews } = state.loaded;
    const stats = el("div", "dc-bil-stats");
    for (const [name, count] of Object.entries(counts)) {
      const stat = el("div", "dc-bil-stat");
      stat.setAttribute("data-billing-count", `${name}/${count}`);
      stat.appendChild(
        el(
          "span",
          "dc-bil-stat-label",
          STATES[name as Review["state"]] ?? name,
        ),
      );
      stat.appendChild(el("span", "dc-bil-stat-value", String(count)));
      stats.appendChild(stat);
    }
    card.appendChild(stats);
    if (reviews.length === 0) {
      card.appendChild(el("p", undefined, "Nothing matches this choice."));
      return card;
    }
    const list = el("ul", "dc-bil-list");
    for (const review of reviews) {
      const item = el("li");
      const open = el("button", "dc-bil-item-btn");
      open.type = "button";
      open.setAttribute("data-review-session-id", review.session_id);
      open.setAttribute(
        "aria-pressed",
        String(review.session_id === state.selected),
      );
      const top = el("div");
      top.appendChild(stateBadge(review.state));
      top.appendChild(el("strong", undefined, review.source_booking_id));
      open.appendChild(top);
      const [expected, invoiced] = amounts(review);
      open.appendChild(
        el("div", undefined, `Expected ${expected} · Invoiced ${invoiced}`),
      );
      for (const reason of review.reasons)
        open.appendChild(el("div", undefined, REASONS[reason]));
      open.addEventListener("click", () => void loadDetail(review.session_id), {
        signal,
      });
      item.appendChild(open);
      list.appendChild(item);
    }
    card.appendChild(list);
    return card;
  }

  function comparison(): HTMLElement | null {
    if (!operations.canCompare || !operations.compareDay) return null;
    const card = el("section", "dc-bil-card");
    card.appendChild(el("h2", undefined, "Compare one day again"));
    if (state.compareError) card.appendChild(failure(state.compareError));
    if (state.notice) {
      const done = el("div", "dc-bil-banner dc-bil-banner-ok", state.notice);
      done.setAttribute("role", "status");
      card.appendChild(done);
    }
    const controls = el("div", "dc-bil-row");
    const label = el("label", undefined, "Booked day ");
    const date = el("input");
    date.type = "date";
    date.value = state.compareDate;
    date.disabled = state.comparing;
    date.setAttribute("data-billing-date", "true");
    date.addEventListener(
      "change",
      () => {
        state.compareDate = date.value;
        state.unanswered = null;
        state.compareError = null;
        state.notice = null;
        render();
      },
      { signal },
    );
    label.appendChild(date);
    controls.appendChild(label);
    const press = button(
      state.comparing
        ? "Comparing…"
        : state.unanswered
          ? "Try again (same request)"
          : "Compare",
      "billing-compare",
      () => void compare(),
      true,
    );
    press.disabled = state.comparing || !state.compareDate;
    controls.appendChild(press);
    card.appendChild(controls);
    return card;
  }

  function drawer(): HTMLElement {
    const card = el("section", "dc-bil-card");
    card.setAttribute("data-billing-drawer", "true");
    card.appendChild(el("h2", undefined, "Why it needs a look"));
    if (state.detailError) card.appendChild(failure(state.detailError));
    if (!state.detail) {
      if (!state.detailError)
        card.appendChild(
          el("p", undefined, state.selected ? "Loading…" : "Open a booking."),
        );
      return card;
    }
    const { review, invoices, history } = state.detail;
    const [expected, invoiced] = amounts(review);
    const top = el("div");
    top.setAttribute("data-review-state", review.state);
    top.appendChild(stateBadge(review.state));
    top.appendChild(el("strong", undefined, review.source_booking_id));
    card.appendChild(top);
    for (const reason of review.reasons) {
      const text = el("p", undefined, REASONS[reason]);
      text.setAttribute("data-review-reason", reason);
      card.appendChild(text);
    }
    const notes: [string, string][] = review.notes.map((note) => [
      note,
      NOTES[note],
    ]);
    if (review.dialyzer_replaced) notes.push(["dialyzer_replaced", REPLACED]);
    for (const [note, shown] of notes) {
      const text = el("p", "dc-bil-banner dc-bil-banner-info", shown);
      text.setAttribute("data-billing-note", note);
      card.appendChild(text);
    }
    const facts = el("dl", "dc-bil-kv");
    const fact = (name: string, value: string): void => {
      facts.appendChild(el("dt", undefined, name));
      facts.appendChild(el("dd", undefined, value));
    };
    fact("Booked for", review.booked_date);
    fact(
      "Delivered on",
      review.delivered_on ??
        (review.reasons.includes("not_finished")
          ? "Not finished yet"
          : "Not delivered"),
    );
    fact("Dialyzer", review.ownership ?? "Unknown");
    fact("Expected code", review.expected_code ?? "Unknown");
    fact("Expected amount", expected);
    fact("Invoiced amount", invoiced);
    if (review.due_on) fact("Invoice due by", review.due_on);
    card.appendChild(facts);
    const known = review.invoice;
    if (
      known &&
      known.amount_minor !== null &&
      review.expected_amount_minor !== null &&
      known.currency !== null &&
      known.currency === review.expected_currency &&
      Number.isSafeInteger(known.amount_minor) &&
      Number.isSafeInteger(review.expected_amount_minor) &&
      known.amount_minor !== review.expected_amount_minor
    ) {
      const text = el(
        "p",
        "dc-bil-banner",
        `Difference ${formatAmountOrUnknown(
          known.amount_minor - review.expected_amount_minor,
          known.currency,
        )}. It ranks this review and is not money that was lost or recovered.`,
      );
      text.setAttribute("data-billing-difference", "true");
      card.appendChild(text);
    }

    card.appendChild(el("h3", undefined, "Invoice lines"));
    if (invoices.length === 0)
      card.appendChild(el("p", undefined, "No invoice has arrived."));
    const newest = new Map<string, number>();
    for (const line of invoices) {
      const name = `${line.source}/${line.line_ref}`;
      newest.set(name, Math.max(newest.get(name) ?? 0, line.revision));
    }
    const lines = el("ul", "dc-bil-list");
    for (const line of invoices) {
      const name = `${line.source}/${line.line_ref}`;
      const current = newest.get(name) === line.revision;
      const item = el(
        "li",
        "dc-bil-banner",
        `${current ? "Current" : "Replaced"} · ${name}, revision ${line.revision} · ${line.service_date} · ${line.code} · ${formatAmountOrUnknown(line.amount_minor, line.currency)} · Dialyzer ${line.ownership ?? "Unknown"}`,
      );
      item.setAttribute(
        "data-invoice-line",
        `${name}/${line.revision}/${current ? "current" : "replaced"}`,
      );
      lines.appendChild(item);
    }
    card.appendChild(lines);

    card.appendChild(el("h3", undefined, "Earlier results"));
    const past = el("ul", "dc-bil-list");
    for (const item of history) {
      const why = item.reasons.map((reason) => REASONS[reason]).join(" ");
      past.appendChild(
        el(
          "li",
          "dc-bil-banner",
          `${new Date(item.compared_at).toLocaleString()} · ${STATES[item.state]}${why ? ` · ${why}` : ""}`,
        ),
      );
    }
    card.appendChild(past);
    return card;
  }

  function render(): void {
    if (disposed) return;
    focusKept(() => {
      const view = el("div", "dc-bil");
      const grid = el("div", "dc-bil-grid");
      const left = el("div", "dc-bil-stack");
      const compareCard = comparison();
      left.appendChild(queue());
      if (compareCard) left.appendChild(compareCard);
      grid.appendChild(left);
      grid.appendChild(drawer());
      view.appendChild(grid);
      root.replaceChildren(el("style", undefined, BILLING_STYLES), view);
    });
  }

  void reload();

  return () => {
    if (disposed) return;
    disposed = true;
    controller.abort();
    root.replaceChildren();
  };
}
