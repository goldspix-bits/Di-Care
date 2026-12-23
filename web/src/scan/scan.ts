import {
  formatStockError,
  isByoComplete,
  normalizeCode,
  serialHardStopReason,
} from "./contract.js";
import type {
  KitComponent,
  KitRecipe,
  LotView,
  ScanOperations,
  SerialView,
  UseView,
} from "./types.ts";

const SCAN_STYLES = `
.dc-scan {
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
.dc-scan *, .dc-scan *::before, .dc-scan *::after { box-sizing: border-box; }
.dc-scan-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-scan-grid {
    grid-template-columns: minmax(400px, 1.15fr) minmax(340px, 0.85fr);
    align-items: start;
  }
}
.dc-scan-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-scan-card h2, .dc-scan-card h3 { margin: 0 0 12px 0; font-size: 1rem; font-weight: 650; }
.dc-scan-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.dc-scan-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.dc-scan-field label { font-size: 0.85rem; color: var(--dc-muted); font-weight: 600; }
.dc-scan input[type="text"], .dc-scan select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 0.92rem;
  background: #fff;
  color: var(--dc-text);
}
.dc-scan-btn {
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
.dc-scan-btn-primary { background: var(--dc-accent); border-color: var(--dc-accent); color: #fff; }
.dc-scan-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-scan-btn:focus-visible, .dc-scan input:focus-visible, .dc-scan select:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-scan-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
}
.dc-scan-badge-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-scan-badge-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-scan-badge-err { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-scan-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
  border: 1px solid var(--dc-border);
  background: #fafbfc;
}
.dc-scan-banner-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); border-color: #f3d78a; }
.dc-scan-banner-err { background: var(--dc-err-bg); color: var(--dc-err-fg); border-color: #f5c2c7; }
.dc-scan-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border-color: #b7dfbf; }
.dc-scan-list { list-style: none; padding: 0; margin: 8px 0 0 0; display: flex; flex-direction: column; gap: 8px; }
.dc-scan-item {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
  word-break: break-word;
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

type AddedComponent = KitComponent & {
  lot_code: string;
  item_code: string;
};

type ScanState = {
  sessionId: string;
  sessionVersion: number;
  kits: KitRecipe[];
  selectedRecipeId: string | null;
  serialQuery: string;
  serial: SerialView | null;
  capture: "barcode" | "manual";
  captureReason: string;
  byoSerialMatches: boolean;
  byoModelMatches: boolean;
  byoNotExpired: boolean;
  lotQuery: string;
  lotMatches: LotView[];
  selectedLotId: string | null;
  componentQty: string;
  substitutedFor: string;
  substitutionReason: string;
  components: AddedComponent[];
  pendingKey: string | null;
  pendingOccurredAt: string | null;
  lastError: string | null;
  lastErrorRetry: "same_key" | "refresh" | "never" | null;
  lastErrorHardStop: boolean;
  notice: string | null;
  recordedUse: UseView | null;
  busy: boolean;
};

export function mountScan(
  root: HTMLElement,
  operations: ScanOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;
  const nextKey = operations.createIdempotencyKey ?? defaultKeyGen();
  const nowIso = operations.now ?? (() => new Date().toISOString());

  let disposed = false;
  let seq = 0;

  const state: ScanState = {
    sessionId: operations.sessionId,
    sessionVersion: operations.sessionVersion,
    kits: [],
    selectedRecipeId: null,
    serialQuery: "",
    serial: null,
    capture: "barcode",
    captureReason: "",
    byoSerialMatches: false,
    byoModelMatches: false,
    byoNotExpired: false,
    lotQuery: "",
    lotMatches: [],
    selectedLotId: null,
    componentQty: "1",
    substitutedFor: "",
    substitutionReason: "",
    components: [],
    pendingKey: null,
    pendingOccurredAt: null,
    lastError: null,
    lastErrorRetry: null,
    lastErrorHardStop: false,
    notice: null,
    recordedUse: null,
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

  function clearPending(): void {
    state.pendingKey = null;
    state.pendingOccurredAt = null;
  }

  function focusSelector(selector: string): void {
    if (disposed) return;
    const node = (
      root as unknown as { querySelector?: (s: string) => HTMLElement | null }
    ).querySelector?.(selector);
    if (node && typeof node.focus === "function") node.focus();
  }

  async function loadInitialKits(): Promise<void> {
    try {
      const res = await operations.readKits();
      if (disposed) return;
      state.kits = res.kits;
      if (!state.selectedRecipeId && res.kits.length > 0) {
        state.selectedRecipeId = res.kits[0].recipe_id;
      }
      render();
    } catch (err) {
      if (disposed) return;
      state.lastError = formatStockError(err).message;
      render();
    }
  }

  async function lookupSerial(code: string): Promise<void> {
    const trimmed = code.trim();
    if (!trimmed || disposed) return;
    const mySeq = ++seq;
    state.busy = true;
    state.lastError = null;
    state.lastErrorHardStop = false;
    state.notice = null;
    clearPending();
    render();
    try {
      const view = await operations.readSerial({ serial: trimmed });
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      state.serial = view;
      state.serialQuery = "";
      state.byoSerialMatches = false;
      state.byoModelMatches = false;
      state.byoNotExpired = false;
      render();
      focusSelector('[data-scan-serial-input="true"]');
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      state.serial = null;
      const formatted = formatStockError(err);
      state.lastError = formatted.message;
      state.lastErrorRetry = formatted.retryable;
      state.lastErrorHardStop = formatted.hardStop;
      render();
    }
  }

  async function lookupLot(code: string): Promise<void> {
    const trimmed = code.trim();
    if (!trimmed || disposed) return;
    const mySeq = ++seq;
    state.busy = true;
    state.lastError = null;
    render();
    try {
      const res = await operations.findLots({ code: trimmed });
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      state.lotMatches = res.lots;
      state.selectedLotId = res.lots.length === 1 ? res.lots[0].lot_id : null;
      if (res.lots.length === 0) {
        state.lastError = `Unknown lot code "${trimmed}" in this scope.`;
      }
      render();
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      state.lotMatches = [];
      state.selectedLotId = null;
      state.lastError = formatStockError(err).message;
      render();
    }
  }

  function addSelectedLot(): void {
    const lot = state.lotMatches.find((l) => l.lot_id === state.selectedLotId);
    if (!lot) return;
    const qty = state.componentQty.trim() || "1";
    const subFor = state.substitutedFor.trim();
    const subReason = normalizeCode(state.substitutionReason);
    if (subFor && !subReason) {
      state.lastError = "Substitution requires a reason code.";
      render();
      return;
    }
    state.components.push({
      line_id: nextKey(),
      lot_id: lot.lot_id,
      lot_code: lot.lot_code,
      item_code: lot.item_code,
      quantity: qty,
      substituted_for: subFor || null,
      substitution_reason: subFor ? subReason : null,
    });
    state.lotQuery = "";
    state.lotMatches = [];
    state.selectedLotId = null;
    state.substitutedFor = "";
    state.substitutionReason = "";
    clearPending();
    render();
    focusSelector('[data-scan-lot-input="true"]');
  }

  async function submitUse(): Promise<void> {
    if (disposed || !state.serial || !state.selectedRecipeId) return;
    const hardStop = serialHardStopReason(state.serial);
    if (hardStop) {
      state.lastError = `HARD STOP: ${hardStop}`;
      state.lastErrorHardStop = true;
      state.lastErrorRetry = "never";
      render();
      return;
    }
    if (state.capture === "manual" && !normalizeCode(state.captureReason)) {
      state.lastError = "Manual capture requires a reason code.";
      render();
      return;
    }
    if (
      state.serial.owner === "BYO" &&
      !isByoComplete({
        serial_matches: state.byoSerialMatches,
        model_matches: state.byoModelMatches,
        not_expired: state.byoNotExpired,
      })
    ) {
      state.lastError =
        "Patient-owned (BYO) dialyzer requires all three visual confirmations.";
      render();
      return;
    }

    const key = state.pendingKey ?? nextKey();
    const occurredAt = state.pendingOccurredAt ?? nowIso();
    state.pendingKey = key;
    state.pendingOccurredAt = occurredAt;
    state.busy = true;
    state.lastError = null;
    state.lastErrorHardStop = false;
    state.notice = null;
    const mySeq = ++seq;
    render();

    try {
      const res = await operations.recordUse({
        session_id: state.sessionId,
        key,
        version: state.sessionVersion,
        body: {
          occurred_at: occurredAt,
          serial: state.serial.serial,
          serial_version: state.serial.version,
          capture: state.capture,
          capture_reason:
            state.capture === "manual"
              ? normalizeCode(state.captureReason)
              : null,
          byo_check:
            state.serial.owner === "BYO"
              ? {
                  serial_matches: true,
                  model_matches: true,
                  not_expired: true,
                }
              : null,
          kit: {
            recipe_id: state.selectedRecipeId,
            components: state.components.map((c) => ({
              line_id: c.line_id,
              lot_id: c.lot_id,
              quantity: c.quantity,
              substituted_for: c.substituted_for ?? null,
              substitution_reason: c.substitution_reason ?? null,
            })),
          },
        },
      });
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      clearPending();
      state.recordedUse = res.use;
      state.sessionVersion = res.session.version;
      state.notice = `Saved use ${res.use.use_id} (receipt ${res.receipt.event_id}).`;
      render();
    } catch (err) {
      if (disposed || mySeq !== seq) return;
      state.busy = false;
      const formatted = formatStockError(err);
      state.lastError = formatted.message;
      state.lastErrorRetry = formatted.retryable;
      state.lastErrorHardStop = formatted.hardStop;
      if (formatted.retryable !== "same_key") clearPending();
      if (formatted.code === "use_already_recorded") {
        try {
          const existing = await operations.readUse({
            session_id: state.sessionId,
          });
          if (!disposed) state.recordedUse = existing;
        } catch {
          // Leave existing error message intact
        }
      }
      render();
    }
  }

  async function checkReceipt(): Promise<void> {
    if (disposed || !state.pendingKey) return;
    try {
      const receipt = await operations.readReceipt({ key: state.pendingKey });
      if (disposed) return;
      clearPending();
      state.lastError = null;
      state.notice = `Command already saved (receipt ${receipt.event_id}).`;
      try {
        state.recordedUse = await operations.readUse({
          session_id: state.sessionId,
        });
      } catch {
        // Ignore if not visible yet
      }
      render();
    } catch (err) {
      if (disposed) return;
      state.lastError = `Receipt lookup failed: ${formatStockError(err).message}`;
      render();
    }
  }

  function buildCaptureCard(): HTMLElement {
    const card = el("section", "dc-scan-card");
    card.appendChild(el("h2", undefined, "Chairside Serial & Kit Use (S2)"));

    if (state.lastError) {
      const cls = state.lastErrorHardStop
        ? "dc-scan-banner dc-scan-banner-err"
        : "dc-scan-banner dc-scan-banner-warn";
      const box = el("div", cls, state.lastError);
      box.setAttribute("role", "alert");
      box.setAttribute(
        "data-scan-error",
        state.lastErrorHardStop ? "hard-stop" : "error",
      );
      card.appendChild(box);
    }
    if (state.notice) {
      const ok = el("div", "dc-scan-banner dc-scan-banner-ok", state.notice);
      ok.setAttribute("data-scan-notice", "true");
      card.appendChild(ok);
    }

    // Dialyzer serial lookup
    const serialField = el("div", "dc-scan-field");
    serialField.appendChild(
      el("label", undefined, "Scan dialyzer serial (press Enter)"),
    );
    const sRow = el("div", "dc-scan-row");
    const sInput = el("input");
    sInput.type = "text";
    sInput.value = state.serialQuery;
    sInput.setAttribute("data-scan-serial-input", "true");
    sInput.addEventListener(
      "keydown",
      (ev) => {
        if ((ev as KeyboardEvent).key === "Enter") {
          ev.preventDefault();
          void lookupSerial(sInput.value);
        }
      },
      { signal },
    );
    sRow.appendChild(sInput);
    const sBtn = el("button", "dc-scan-btn", "Lookup serial");
    sBtn.type = "button";
    sBtn.addEventListener("click", () => void lookupSerial(sInput.value), {
      signal,
    });
    sRow.appendChild(sBtn);
    serialField.appendChild(sRow);
    card.appendChild(serialField);

    if (state.serial) {
      const s = state.serial;
      const stop = serialHardStopReason(s);
      const info = el(
        "div",
        stop
          ? "dc-scan-banner dc-scan-banner-err"
          : "dc-scan-banner dc-scan-banner-ok",
      );
      info.setAttribute("data-scan-serial-view", s.serial);
      info.appendChild(
        el(
          "div",
          undefined,
          `${s.serial} · Owner: ${s.owner} · State: ${s.state} · Uses: ${s.uses}/${s.max_uses} · v${s.version}`,
        ),
      );
      if (stop) info.appendChild(el("strong", undefined, stop));
      card.appendChild(info);

      if (s.owner === "BYO") {
        const byo = el("div", "dc-scan-banner");
        byo.setAttribute("data-scan-byo-section", "true");
        byo.appendChild(
          el("h3", undefined, "BYO Visual Verification (all 3 required)"),
        );
        const mk = (
          attr: string,
          label: string,
          checked: boolean,
          onChange: (v: boolean) => void,
        ) => {
          const l = el("label");
          l.style.display = "block";
          const cb = el("input");
          cb.type = "checkbox";
          cb.checked = checked;
          cb.setAttribute(attr, "true");
          cb.addEventListener(
            "change",
            () => {
              onChange(cb.checked);
              clearPending();
              render();
            },
            { signal },
          );
          l.appendChild(cb);
          l.appendChild(doc.createTextNode(` ${label}`));
          byo.appendChild(l);
        };
        mk(
          "data-byo-serial-matches",
          "Serial matches patient unit",
          state.byoSerialMatches,
          (v) => (state.byoSerialMatches = v),
        );
        mk(
          "data-byo-model-matches",
          "Model matches prescription",
          state.byoModelMatches,
          (v) => (state.byoModelMatches = v),
        );
        mk(
          "data-byo-not-expired",
          "Unit is not expired",
          state.byoNotExpired,
          (v) => (state.byoNotExpired = v),
        );
        card.appendChild(byo);
      }
    }

    // Capture mode (barcode vs manual with required reason code)
    const capRow = el("div", "dc-scan-row");
    const capLabel = el("label", undefined, "Capture: ");
    const capSelect = el("select");
    capSelect.setAttribute("data-scan-capture-mode", "true");
    for (const [val, text] of [
      ["barcode", "Barcode scanner"],
      ["manual", "Manual (not counted as barcode)"],
    ] as const) {
      const opt = el("option", undefined, text);
      opt.value = val;
      if (val === state.capture) opt.selected = true;
      capSelect.appendChild(opt);
    }
    capSelect.addEventListener(
      "change",
      () => {
        state.capture = capSelect.value as "barcode" | "manual";
        clearPending();
        render();
      },
      { signal },
    );
    capLabel.appendChild(capSelect);
    capRow.appendChild(capLabel);

    if (state.capture === "manual") {
      const rInput = el("input");
      rInput.type = "text";
      rInput.placeholder = "Reason code (e.g. torn_label)";
      rInput.value = state.captureReason;
      rInput.setAttribute("data-scan-capture-reason", "true");
      rInput.addEventListener(
        "input",
        () => {
          state.captureReason = rInput.value;
          clearPending();
        },
        { signal },
      );
      capRow.appendChild(rInput);
    }
    card.appendChild(capRow);

    // Kit recipe selection
    const recipeField = el("div", "dc-scan-field");
    recipeField.style.marginTop = "10px";
    recipeField.appendChild(el("label", undefined, "Kit recipe"));
    const rSelect = el("select");
    rSelect.setAttribute("data-scan-recipe-select", "true");
    for (const kit of state.kits) {
      const opt = el("option", undefined, `${kit.code} (rev ${kit.revision})`);
      opt.value = kit.recipe_id;
      if (kit.recipe_id === state.selectedRecipeId) opt.selected = true;
      rSelect.appendChild(opt);
    }
    rSelect.addEventListener(
      "change",
      () => {
        state.selectedRecipeId = rSelect.value;
        clearPending();
      },
      { signal },
    );
    recipeField.appendChild(rSelect);
    card.appendChild(recipeField);

    // Lot lookup & disambiguation
    const lotSec = el("div", "dc-scan-banner");
    lotSec.appendChild(el("h3", undefined, "Actual Kit Lot Lookup"));
    const lotRow = el("div", "dc-scan-row");
    const lotInput = el("input");
    lotInput.type = "text";
    lotInput.placeholder = "Scan lot code";
    lotInput.value = state.lotQuery;
    lotInput.setAttribute("data-scan-lot-input", "true");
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
    const lBtn = el("button", "dc-scan-btn", "Find lot");
    lBtn.type = "button";
    lBtn.addEventListener("click", () => void lookupLot(lotInput.value), {
      signal,
    });
    lotRow.appendChild(lBtn);
    lotSec.appendChild(lotRow);

    if (state.lotMatches.length > 0) {
      const matchRow = el("div", "dc-scan-row");
      matchRow.style.marginTop = "8px";
      const mSelect = el("select");
      mSelect.setAttribute("data-scan-lot-match", "true");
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
        () => {
          state.selectedLotId = mSelect.value;
        },
        { signal },
      );
      matchRow.appendChild(mSelect);

      const qInput = el("input");
      qInput.type = "text";
      qInput.value = state.componentQty;
      qInput.setAttribute("data-scan-component-qty", "true");
      qInput.addEventListener(
        "input",
        () => (state.componentQty = qInput.value),
        {
          signal,
        },
      );
      matchRow.appendChild(qInput);

      const addBtn = el("button", "dc-scan-btn", "Add component");
      addBtn.type = "button";
      addBtn.setAttribute("data-scan-add-component", "true");
      addBtn.addEventListener("click", addSelectedLot, { signal });
      matchRow.appendChild(addBtn);
      lotSec.appendChild(matchRow);
    }

    if (state.components.length > 0) {
      const ul = el("ul", "dc-scan-list");
      for (const c of state.components) {
        ul.appendChild(
          el(
            "li",
            "dc-scan-item",
            `${c.item_code} · lot ${c.lot_code} · qty ${c.quantity}${c.substituted_for ? ` (sub for ${c.substituted_for}: ${c.substitution_reason})` : ""}`,
          ),
        );
      }
      lotSec.appendChild(ul);
    }
    card.appendChild(lotSec);

    // Submit / Retry / Receipt check
    const submitRow = el("div", "dc-scan-row");
    const canRetry =
      !state.lastErrorHardStop &&
      state.lastErrorRetry !== "never" &&
      state.pendingKey !== null;
    const submitBtn = el(
      "button",
      "dc-scan-btn dc-scan-btn-primary",
      state.busy
        ? "Submitting…"
        : canRetry
          ? "Retry submit (same key)"
          : "Record accepted use",
    );
    submitBtn.type = "button";
    submitBtn.setAttribute("data-scan-submit", "true");
    submitBtn.disabled =
      state.busy ||
      !state.serial ||
      !state.selectedRecipeId ||
      Boolean(state.serial && serialHardStopReason(state.serial)) ||
      (state.lastErrorHardStop && state.lastErrorRetry === "never");
    submitBtn.addEventListener("click", () => void submitUse(), { signal });
    submitRow.appendChild(submitBtn);

    if (canRetry) {
      const checkBtn = el("button", "dc-scan-btn", "Check saved receipt");
      checkBtn.type = "button";
      checkBtn.setAttribute("data-scan-check-receipt", "true");
      checkBtn.addEventListener("click", () => void checkReceipt(), { signal });
      submitRow.appendChild(checkBtn);
    }
    card.appendChild(submitRow);

    return card;
  }

  function buildReceiptCard(): HTMLElement {
    const card = el("section", "dc-scan-card");
    card.setAttribute("data-scan-receipts", "true");
    card.appendChild(el("h2", undefined, "Recorded Use"));
    if (!state.recordedUse) {
      card.appendChild(
        el(
          "p",
          undefined,
          "No accepted use recorded yet. The server decides ownership, eligibility, and stock movements.",
        ),
      );
      return card;
    }
    const u = state.recordedUse;
    const ok = el("div", "dc-scan-banner dc-scan-banner-ok");
    ok.setAttribute("data-recorded-use-id", u.use_id);
    ok.appendChild(
      el(
        "div",
        undefined,
        `${u.serial} · ${u.ownership} · Use ${u.use_no}/${u.max_uses} · Capture: ${u.capture} · Verification: ${u.verification}`,
      ),
    );
    card.appendChild(ok);
    const ul = el("ul", "dc-scan-list");
    for (const m of u.movements) {
      ul.appendChild(
        el(
          "li",
          "dc-scan-item",
          `Movement: ${m.kind} · lot ${m.lot_id} · qty ${m.quantity}`,
        ),
      );
    }
    card.appendChild(ul);
    return card;
  }

  function render(): void {
    if (disposed) return;
    const style = el("style", undefined, SCAN_STYLES);
    const shell = el("div", "dc-scan");
    const grid = el("div", "dc-scan-grid");
    grid.appendChild(buildCaptureCard());
    grid.appendChild(buildReceiptCard());
    shell.appendChild(grid);
    root.replaceChildren(style, shell);
  }

  render();
  void loadInitialKits();

  return () => {
    if (disposed) return;
    disposed = true;
    seq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
