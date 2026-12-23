import {
  formatCountError,
  formatLateMovementsBanner,
  formatMinorEstimate,
  isValidObservedQuantity,
} from "./contract.js";
import type {
  CountsOperations,
  CountView,
  LotView,
  VarianceCase,
} from "./types.ts";

const COUNTS_STYLES = `
.dc-cnt {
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
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-cnt *, .dc-cnt *::before, .dc-cnt *::after { box-sizing: border-box; }
.dc-cnt-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-cnt-grid {
    grid-template-columns: minmax(380px, 1.05fr) minmax(380px, 0.95fr);
    align-items: start;
  }
}
.dc-cnt-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-cnt-card h2, .dc-cnt-card h3 { margin: 0 0 12px 0; font-size: 1rem; font-weight: 650; }
.dc-cnt-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.dc-cnt-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.dc-cnt-field label { font-size: 0.85rem; color: var(--dc-muted); font-weight: 600; }
.dc-cnt input[type="text"], .dc-cnt select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 0.92rem;
  background: #fff;
  color: var(--dc-text);
}
.dc-cnt-btn {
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
.dc-cnt-btn-primary { background: var(--dc-accent); border-color: var(--dc-accent); color: #fff; }
.dc-cnt-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-cnt-btn:focus-visible, .dc-cnt input:focus-visible, .dc-cnt select:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-cnt-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 600;
  background: #eceff1;
  color: #37474f;
  margin-right: 4px;
}
.dc-cnt-badge-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-cnt-badge-err { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-cnt-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
  border: 1px solid var(--dc-border);
  background: #fafbfc;
}
.dc-cnt-banner-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); border-color: #f3d78a; }
.dc-cnt-banner-err { background: var(--dc-err-bg); color: var(--dc-err-fg); border-color: #f5c2c7; }
.dc-cnt-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border-color: #b7dfbf; }
.dc-cnt-list { list-style: none; padding: 0; margin: 8px 0 0 0; display: flex; flex-direction: column; gap: 8px; }
.dc-cnt-case-btn {
  width: 100%;
  text-align: left;
  border: 1px solid var(--dc-border);
  background: #fff;
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.dc-cnt-case-btn[aria-selected="true"] { border-color: var(--dc-accent); background: #f0f6fc; }
.dc-cnt-kv {
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr);
  gap: 6px 12px;
  font-size: 0.88rem;
  margin: 8px 0;
}
.dc-cnt-kv dt { color: var(--dc-muted); }
.dc-cnt-kv dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; word-break: break-all; }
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

type CountsState = {
  lotQuery: string;
  lotMatches: LotView[];
  selectedLotId: string | null;
  observed: string;
  reportedCause: string;
  openCasesCount: number;
  cases: VarianceCase[];
  selectedCaseId: string | null;
  selectedCount: CountView | null;
  pendingKey: string | null;
  pendingCountedAt: string | null;
  error: string | null;
  notice: string | null;
  busy: boolean;
};

export function mountCounts(
  root: HTMLElement,
  operations: CountsOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;
  const nextKey = operations.createIdempotencyKey ?? defaultKeyGen();
  const nowIso = operations.now ?? (() => new Date().toISOString());

  let disposed = false;
  let seq = 0;

  const state: CountsState = {
    lotQuery: "",
    lotMatches: [],
    selectedLotId: null,
    observed: "",
    reportedCause: "",
    openCasesCount: 0,
    cases: [],
    selectedCaseId: null,
    selectedCount: null,
    pendingKey: null,
    pendingCountedAt: null,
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

  async function refreshCases(): Promise<void> {
    if (disposed) return;
    const mySeq = ++seq;
    try {
      const collected: VarianceCase[] = [];
      let total = 0;
      let cursor: string | null = null;
      do {
        const page = await operations.readVarianceCases({ cursor, limit: 100 });
        if (disposed || mySeq !== seq) return;
        total = page.open_cases;
        collected.push(...page.cases);
        cursor = page.next_cursor;
      } while (cursor);
      state.openCasesCount = total;
      state.cases = collected;
      if (
        collected.length > 0 &&
        !collected.some((c) => c.case_id === state.selectedCaseId)
      ) {
        state.selectedCaseId = collected[0].case_id;
      }
      render();
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      state.error = formatCountError(err).message;
      render();
    }
  }

  async function openCaseEvidence(item: VarianceCase): Promise<void> {
    if (disposed) return;
    state.selectedCaseId = item.case_id;
    state.error = null;
    render();
    try {
      const count = await operations.readCount({ count_id: item.count_id });
      if (disposed) return;
      state.selectedCount = count;
      render();
    } catch (err) {
      if (disposed) return;
      state.error = formatCountError(err).message;
      render();
    }
  }

  async function lookupLot(code: string): Promise<void> {
    const trimmed = code.trim();
    if (!trimmed || disposed) return;
    state.lotQuery = trimmed;
    state.error = null;
    render();
    try {
      const res = await operations.findLots({ code: trimmed });
      if (disposed) return;
      state.lotMatches = res.lots;
      state.selectedLotId = res.lots.length === 1 ? res.lots[0].lot_id : null;
      if (res.lots.length === 0) {
        state.error = `No lot found for "${trimmed}" in this scope.`;
      }
      render();
    } catch (err) {
      if (disposed) return;
      state.error = formatCountError(err).message;
      render();
    }
  }

  async function submitCount(): Promise<void> {
    if (disposed) return;
    const lot = state.lotMatches.find((l) => l.lot_id === state.selectedLotId);
    if (!lot) {
      state.error = "Select a lot before recording a count.";
      render();
      return;
    }
    if (!isValidObservedQuantity(state.observed)) {
      state.error = "Observed quantity must be a non-negative number string.";
      render();
      return;
    }
    const key = state.pendingKey ?? nextKey();
    const countedAt = state.pendingCountedAt ?? nowIso();
    state.pendingKey = key;
    state.pendingCountedAt = countedAt;
    state.busy = true;
    state.error = null;
    state.notice = null;
    render();
    try {
      const res = await operations.recordCount({
        key,
        body: {
          counted_at: countedAt,
          lines: [
            {
              item_id: lot.item_id,
              lot_id: lot.lot_id,
              observed: state.observed.trim(),
              reported_cause: state.reportedCause.trim() || null,
            },
          ],
        },
      });
      if (disposed) return;
      state.busy = false;
      state.pendingKey = null;
      state.pendingCountedAt = null;
      state.selectedCount = res.count;
      state.notice = `Count saved (receipt ${res.receipt.event_id}).`;
      await refreshCases();
    } catch (err) {
      if (disposed) return;
      state.busy = false;
      const formatted = formatCountError(err);
      if (formatted.retryable !== "same_key") {
        state.pendingKey = null;
        state.pendingCountedAt = null;
      }
      state.error = formatted.message;
      render();
    }
  }

  function buildLeftColumn(): HTMLElement {
    const col = el("div");
    col.style.display = "flex";
    col.style.flexDirection = "column";
    col.style.gap = "16px";

    const recordCard = el("section", "dc-cnt-card");
    recordCard.appendChild(el("h2", undefined, "Record Stock Count (S3)"));
    if (state.error) {
      const err = el("div", "dc-cnt-banner dc-cnt-banner-err", state.error);
      err.setAttribute("role", "alert");
      recordCard.appendChild(err);
    }
    if (state.notice) {
      recordCard.appendChild(
        el("div", "dc-cnt-banner dc-cnt-banner-ok", state.notice),
      );
    }
    const lotRow = el("div", "dc-cnt-row");
    const lotInput = el("input");
    lotInput.type = "text";
    lotInput.placeholder = "Scan or enter lot code";
    lotInput.value = state.lotQuery;
    lotInput.setAttribute("data-count-lot-input", "true");
    lotInput.addEventListener(
      "keydown",
      (ev) => {
        if ((ev as KeyboardEvent).key === "Enter") {
          ev.preventDefault();
          void lookupLot(lotInput.value);
        }
      },
      { signal },
    );
    lotRow.appendChild(lotInput);
    const findBtn = el("button", "dc-cnt-btn", "Find lot");
    findBtn.type = "button";
    findBtn.addEventListener("click", () => void lookupLot(lotInput.value), {
      signal,
    });
    lotRow.appendChild(findBtn);
    recordCard.appendChild(lotRow);

    if (state.lotMatches.length > 0) {
      const mSelect = el("select");
      mSelect.style.marginTop = "8px";
      mSelect.setAttribute("data-count-lot-select", "true");
      for (const m of state.lotMatches) {
        const opt = el(
          "option",
          undefined,
          `${m.item_code} · ${m.lot_code} (${m.base_unit})`,
        );
        opt.value = m.lot_id;
        if (m.lot_id === state.selectedLotId) opt.selected = true;
        mSelect.appendChild(opt);
      }
      if (!state.selectedLotId)
        state.selectedLotId = state.lotMatches[0].lot_id;
      mSelect.addEventListener(
        "change",
        () => (state.selectedLotId = mSelect.value),
        { signal },
      );
      recordCard.appendChild(mSelect);
    }

    const inputRow = el("div", "dc-cnt-row");
    inputRow.style.marginTop = "10px";
    const obsInput = el("input");
    obsInput.type = "text";
    obsInput.placeholder = "Observed qty (exact string)";
    obsInput.value = state.observed;
    obsInput.setAttribute("data-count-observed", "true");
    obsInput.addEventListener(
      "input",
      () => (state.observed = obsInput.value),
      {
        signal,
      },
    );
    inputRow.appendChild(obsInput);

    const causeInput = el("input");
    causeInput.type = "text";
    causeInput.placeholder = "Reported cause (optional)";
    causeInput.value = state.reportedCause;
    causeInput.setAttribute("data-count-cause", "true");
    causeInput.addEventListener(
      "input",
      () => (state.reportedCause = causeInput.value),
      { signal },
    );
    inputRow.appendChild(causeInput);

    const submitBtn = el(
      "button",
      "dc-cnt-btn dc-cnt-btn-primary",
      state.busy ? "Saving…" : "Record count",
    );
    submitBtn.type = "button";
    submitBtn.setAttribute("data-count-submit", "true");
    submitBtn.disabled = state.busy;
    submitBtn.addEventListener("click", () => void submitCount(), { signal });
    inputRow.appendChild(submitBtn);
    recordCard.appendChild(inputRow);
    col.appendChild(recordCard);

    const casesCard = el("section", "dc-cnt-card");
    casesCard.appendChild(
      el("h2", undefined, `Open Variance Cases (${state.openCasesCount})`),
    );
    if (state.cases.length === 0) {
      casesCard.appendChild(el("p", undefined, "No open variance cases."));
    } else {
      const ul = el("ul", "dc-cnt-list");
      for (const c of state.cases) {
        const li = el("li");
        const btn = el("button", "dc-cnt-case-btn");
        btn.type = "button";
        btn.setAttribute("data-case-id", c.case_id);
        btn.setAttribute(
          "aria-selected",
          c.case_id === state.selectedCaseId ? "true" : "false",
        );
        btn.appendChild(
          el(
            "div",
            undefined,
            `${c.item_code} · lot ${c.lot_code} · Δ ${c.delta} ${c.base_unit}`,
          ),
        );
        btn.appendChild(
          el(
            "div",
            undefined,
            formatMinorEstimate(c.exposure_minor, c.currency),
          ),
        );
        const badges = el("div");
        badges.style.marginTop = "6px";
        for (const r of c.reasons) {
          const cls =
            r === "missing_cost" || r === "missing_threshold"
              ? "dc-cnt-badge dc-cnt-badge-warn"
              : "dc-cnt-badge dc-cnt-badge-err";
          badges.appendChild(el("span", cls, r));
        }
        btn.appendChild(badges);
        btn.addEventListener("click", () => void openCaseEvidence(c), {
          signal,
        });
        li.appendChild(btn);
        ul.appendChild(li);
      }
      casesCard.appendChild(ul);
    }
    col.appendChild(casesCard);
    return col;
  }

  function buildEvidenceDrawer(): HTMLElement {
    const card = el("section", "dc-cnt-card");
    card.setAttribute("data-count-evidence", "true");
    card.appendChild(el("h2", undefined, "Count Snapshot & Evidence Drawer"));

    if (!state.selectedCount) {
      card.appendChild(
        el(
          "p",
          undefined,
          "Select a variance case or record a count to inspect cutoff evidence.",
        ),
      );
      return card;
    }

    const cv = state.selectedCount;
    const dl = el("dl", "dc-cnt-kv");
    for (const [k, v] of [
      ["Count ID", cv.count_id],
      ["Cutoff (counted_at)", cv.counted_at],
      ["Business date", cv.business_date],
      ["Source version", cv.source_version],
    ]) {
      dl.appendChild(el("dt", undefined, k));
      dl.appendChild(el("dd", undefined, v));
    }
    card.appendChild(dl);

    for (const line of cv.lines) {
      const box = el("div", "dc-cnt-banner");
      box.appendChild(
        el(
          "strong",
          undefined,
          `${line.item_code} · lot ${line.lot_code} (${line.base_unit})`,
        ),
      );
      box.appendChild(
        el(
          "div",
          undefined,
          `Expected: ${line.expected} · Observed: ${line.observed} · Delta: ${line.delta}`,
        ),
      );
      box.appendChild(
        el(
          "div",
          undefined,
          formatMinorEstimate(line.exposure_minor, line.currency),
        ),
      );
      const late = formatLateMovementsBanner(line.late_movements);
      if (late) {
        const lateEl = el("div", "dc-cnt-banner dc-cnt-banner-warn", late);
        lateEl.setAttribute("data-late-movements", String(line.late_movements));
        box.appendChild(lateEl);
      }
      card.appendChild(box);
    }

    const adjNote = el(
      "div",
      "dc-cnt-banner dc-cnt-banner-warn",
      "Independent adjustment / decision actions are unavailable until the S5 contract is published.",
    );
    card.appendChild(adjNote);
    const adjBtn = el(
      "button",
      "dc-cnt-btn",
      "Submit independent adjustment (S5 pending)",
    );
    adjBtn.type = "button";
    adjBtn.disabled = true;
    adjBtn.setAttribute("data-count-adjustment-disabled", "true");
    card.appendChild(adjBtn);

    return card;
  }

  function render(): void {
    if (disposed) return;
    const style = el("style", undefined, COUNTS_STYLES);
    const shell = el("div", "dc-cnt");
    const grid = el("div", "dc-cnt-grid");
    grid.appendChild(buildLeftColumn());
    grid.appendChild(buildEvidenceDrawer());
    shell.appendChild(grid);
    root.replaceChildren(style, shell);
  }

  render();
  void refreshCases();

  return () => {
    if (disposed) return;
    disposed = true;
    seq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
