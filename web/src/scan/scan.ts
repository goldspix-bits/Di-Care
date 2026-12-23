import type {
  ManualUnverifiedEntry,
  ScanOperations,
  ScanPayload,
  ScanReceipt,
  ScanTarget,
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
.dc-scan *, .dc-scan *::before, .dc-scan *::after {
  box-sizing: border-box;
}
.dc-scan-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-scan-grid {
    grid-template-columns: minmax(380px, 1.1fr) minmax(360px, 0.9fr);
    align-items: start;
  }
}
.dc-scan-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-scan-card h2, .dc-scan-card h3 {
  margin: 0 0 12px 0;
  font-size: 1rem;
  font-weight: 650;
}
.dc-scan-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.dc-scan-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}
.dc-scan-field label {
  font-size: 0.85rem;
  color: var(--dc-muted);
  font-weight: 600;
}
.dc-scan input[type="text"], .dc-scan select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 0.95rem;
  background: #ffffff;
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
.dc-scan-btn-primary {
  background: var(--dc-accent);
  border-color: var(--dc-accent);
  color: #ffffff;
}
.dc-scan-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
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
.dc-scan-badge-pending { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-scan-badge-saved { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-scan-badge-rejected { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-scan-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
  border: 1px solid var(--dc-border);
  background: #fafbfc;
}
.dc-scan-banner-warn {
  background: var(--dc-warn-bg);
  color: var(--dc-warn-fg);
  border-color: #f3d78a;
}
.dc-scan-list {
  list-style: none;
  padding: 0;
  margin: 8px 0 0 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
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

function canonicalPayloadKey(payload: ScanPayload): string {
  return JSON.stringify({
    sessionRef: payload.sessionRef,
    dialyzerSerial: payload.dialyzerSerial,
    kitLots: payload.kitLots,
    substitutions: payload.substitutions,
    manualUnverifiedEntries: payload.manualUnverifiedEntries,
    byoVerification: payload.byoVerification,
  });
}

function defaultRequestIdGenerator(): () => string {
  let seq = 0;
  return () => {
    seq += 1;
    if (
      typeof globalThis.crypto !== "undefined" &&
      typeof globalThis.crypto.randomUUID === "function"
    ) {
      return `req-${globalThis.crypto.randomUUID()}`;
    }
    return `req-${Date.now().toString(36)}-${seq}`;
  };
}

type ScanState = {
  payload: ScanPayload;
  scanTarget: ScanTarget;
  plannedComponent: string;
  manualKind: ManualUnverifiedEntry["kind"];
  manualValue: string;
  manualReason: string;
  scannerFocused: boolean;
  duplicateScanNotice: string | null;
  currentRequestId: string | null;
  lastSubmittedKey: string | null;
  canRetryTimeout: boolean;
  busySubmit: boolean;
  busyLookupId: string | null;
  submitError: string | null;
  receipts: ScanReceipt[];
};

export function mountScan(
  root: HTMLElement,
  operations: ScanOperations,
): () => void {
  const doc = root.ownerDocument;
  const controller = new AbortController();
  const { signal } = controller;
  const nextId = operations.createRequestId ?? defaultRequestIdGenerator();

  let disposed = false;
  let submitSeq = 0;
  let lookupSeq = 0;

  const state: ScanState = {
    payload: {
      sessionRef: operations.initialSessionRef ?? "SYN-SES-1",
      dialyzerSerial: "",
      kitLots: [],
      substitutions: [],
      manualUnverifiedEntries: [],
      byoVerification: {
        enabled: false,
        verifiedByStaff: false,
        labelRef: "",
      },
    },
    scanTarget: "dialyzer",
    plannedComponent: "STD_DIALYZER",
    manualKind: "kit_lot",
    manualValue: "",
    manualReason: "",
    scannerFocused: false,
    duplicateScanNotice: null,
    currentRequestId: null,
    lastSubmittedKey: null,
    canRetryTimeout: false,
    busySubmit: false,
    busyLookupId: null,
    submitError: null,
    receipts: [],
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

  function markPayloadEdited(): void {
    state.currentRequestId = null;
    state.lastSubmittedKey = null;
    state.canRetryTimeout = false;
    state.submitError = null;
  }

  function clonePayload(): ScanPayload {
    return {
      sessionRef: state.payload.sessionRef,
      dialyzerSerial: state.payload.dialyzerSerial,
      kitLots: [...state.payload.kitLots],
      substitutions: state.payload.substitutions.map((s) => ({ ...s })),
      manualUnverifiedEntries: state.payload.manualUnverifiedEntries.map(
        (m) => ({ ...m }),
      ),
      byoVerification: { ...state.payload.byoVerification },
    };
  }

  function upsertReceipt(receipt: ScanReceipt): void {
    const idx = state.receipts.findIndex(
      (r) => r.requestId === receipt.requestId,
    );
    if (idx >= 0) {
      state.receipts[idx] = receipt;
    } else {
      state.receipts.unshift(receipt);
    }
  }

  function applyScannedBarcode(raw: string): void {
    const value = raw.trim();
    if (!value) return;

    state.duplicateScanNotice = null;
    if (state.scanTarget === "dialyzer") {
      if (state.payload.dialyzerSerial === value) {
        state.duplicateScanNotice = `Duplicate scan detected for dialyzer serial "${value}".`;
      }
      state.payload.dialyzerSerial = value;
    } else if (state.scanTarget === "kit_lot") {
      if (state.payload.kitLots.includes(value)) {
        state.duplicateScanNotice = `Duplicate scan detected for kit lot "${value}".`;
      }
      state.payload.kitLots.push(value);
    } else if (state.scanTarget === "substitution") {
      const planned = state.plannedComponent.trim() || "PLANNED_COMPONENT";
      const isDup = state.payload.substitutions.some(
        (s) => s.planned === planned && s.actual === value,
      );
      if (isDup) {
        state.duplicateScanNotice = `Duplicate substitution scan detected for "${value}".`;
      }
      state.payload.substitutions.push({ planned, actual: value });
    } else if (state.scanTarget === "byo") {
      state.payload.byoVerification.enabled = true;
      state.payload.byoVerification.labelRef = value;
    }

    markPayloadEdited();
    render();
    recoverScannerFocus();
  }

  function recoverScannerFocus(): void {
    if (disposed) return;
    const input = (
      root as unknown as { querySelector?: (s: string) => HTMLElement | null }
    ).querySelector?.('[data-scan-barcode-input="true"]');
    if (input && typeof input.focus === "function") {
      input.focus();
      state.scannerFocused = true;
    }
  }

  async function runSubmit(): Promise<void> {
    if (disposed || state.busySubmit) return;
    const snapshot = clonePayload();
    const key = canonicalPayloadKey(snapshot);
    const requestId =
      state.currentRequestId && state.lastSubmittedKey === key
        ? state.currentRequestId
        : nextId();

    state.currentRequestId = requestId;
    state.lastSubmittedKey = key;
    state.canRetryTimeout = false;
    state.busySubmit = true;
    state.submitError = null;
    upsertReceipt({
      requestId,
      status: "pending",
      reason: "Awaiting server receipt",
    });

    const seq = ++submitSeq;
    render();

    try {
      const receipt = await operations.submit({ requestId, payload: snapshot });
      if (disposed || seq !== submitSeq) return;
      state.busySubmit = false;
      upsertReceipt(receipt);
      if (receipt.status === "pending") {
        state.canRetryTimeout = true;
      }
      render();
    } catch (err) {
      if (disposed || seq !== submitSeq) return;
      state.busySubmit = false;
      state.canRetryTimeout = true;
      const message =
        err instanceof Error ? err.message : "Scan submit timed out";
      state.submitError = message;
      upsertReceipt({
        requestId,
        status: "pending",
        reason: `Timeout / pending retry (${message})`,
      });
      render();
    }
  }

  async function runLookup(requestId: string): Promise<void> {
    if (disposed) return;
    const seq = ++lookupSeq;
    state.busyLookupId = requestId;
    render();

    try {
      const receipt = await operations.lookupReceipt({ requestId });
      if (disposed || seq !== lookupSeq) return;
      state.busyLookupId = null;
      upsertReceipt(receipt);
      render();
    } catch (err) {
      if (disposed || seq !== lookupSeq) return;
      state.busyLookupId = null;
      state.submitError =
        err instanceof Error ? err.message : "Receipt lookup failed";
      render();
    }
  }

  function buildScannerCard(): HTMLElement {
    const card = el("section", "dc-scan-card");
    card.setAttribute("data-scan-capture", "true");
    card.appendChild(el("h2", undefined, "Chairside Barcode & Component Scan"));

    const sessionField = el("div", "dc-scan-field");
    sessionField.appendChild(el("label", undefined, "Session reference"));
    const sessionInput = el("input");
    sessionInput.type = "text";
    sessionInput.value = state.payload.sessionRef;
    sessionInput.setAttribute("data-scan-session-ref", "true");
    sessionInput.addEventListener(
      "input",
      () => {
        state.payload.sessionRef = sessionInput.value;
        markPayloadEdited();
        renderRequestStatusOnly();
      },
      { signal },
    );
    sessionField.appendChild(sessionInput);
    card.appendChild(sessionField);

    const targetRow = el("div", "dc-scan-row");
    const targetField = el("div", "dc-scan-field");
    targetField.appendChild(el("label", undefined, "Scan target"));
    const targetSelect = el("select");
    targetSelect.setAttribute("data-scan-target", "true");
    const targets: Array<[ScanTarget, string]> = [
      ["dialyzer", "Dialyzer serial"],
      ["kit_lot", "Kit lot"],
      ["substitution", "Actual component substitution"],
      ["byo", "BYO label reference"],
    ];
    for (const [val, label] of targets) {
      const opt = el("option", undefined, label);
      opt.value = val;
      if (val === state.scanTarget) opt.selected = true;
      targetSelect.appendChild(opt);
    }
    targetSelect.value = state.scanTarget;
    targetSelect.addEventListener(
      "change",
      () => {
        state.scanTarget = targetSelect.value as ScanTarget;
        render();
        recoverScannerFocus();
      },
      { signal },
    );
    targetField.appendChild(targetSelect);
    targetRow.appendChild(targetField);

    if (state.scanTarget === "substitution") {
      const plannedField = el("div", "dc-scan-field");
      plannedField.appendChild(el("label", undefined, "Planned component"));
      const plannedInput = el("input");
      plannedInput.type = "text";
      plannedInput.value = state.plannedComponent;
      plannedInput.setAttribute("data-scan-planned", "true");
      plannedInput.addEventListener(
        "input",
        () => {
          state.plannedComponent = plannedInput.value;
        },
        { signal },
      );
      plannedField.appendChild(plannedInput);
      targetRow.appendChild(plannedField);
    }
    card.appendChild(targetRow);

    const barcodeField = el("div", "dc-scan-field");
    barcodeField.appendChild(
      el("label", undefined, "Keyboard scanner input (press Enter)"),
    );
    const scannerRow = el("div", "dc-scan-row");
    const barcodeInput = el("input");
    barcodeInput.type = "text";
    barcodeInput.setAttribute("data-scan-barcode-input", "true");
    barcodeInput.addEventListener(
      "focus",
      () => {
        state.scannerFocused = true;
      },
      { signal },
    );
    barcodeInput.addEventListener(
      "blur",
      () => {
        state.scannerFocused = false;
      },
      { signal },
    );
    barcodeInput.addEventListener(
      "keydown",
      (event) => {
        const keyEvent = event as KeyboardEvent;
        if (keyEvent.key === "Enter") {
          keyEvent.preventDefault();
          const raw = barcodeInput.value;
          barcodeInput.value = "";
          applyScannedBarcode(raw);
        }
      },
      { signal },
    );
    scannerRow.appendChild(barcodeInput);

    const focusBtn = el("button", "dc-scan-btn", "Recover scanner focus");
    focusBtn.type = "button";
    focusBtn.setAttribute("data-scan-focus-recover", "true");
    focusBtn.addEventListener("click", () => recoverScannerFocus(), { signal });
    scannerRow.appendChild(focusBtn);
    barcodeField.appendChild(scannerRow);
    card.appendChild(barcodeField);

    if (state.duplicateScanNotice) {
      const dupBanner = el(
        "div",
        "dc-scan-banner dc-scan-banner-warn",
        state.duplicateScanNotice,
      );
      dupBanner.setAttribute("data-scan-duplicate-notice", "true");
      card.appendChild(dupBanner);
    }

    // Current captured payload summary
    const summary = el("div", "dc-scan-banner");
    summary.setAttribute("data-scan-summary", "true");
    summary.appendChild(
      el(
        "p",
        undefined,
        `Dialyzer serial: ${state.payload.dialyzerSerial || "(none)"}`,
      ),
    );
    summary.appendChild(
      el(
        "p",
        undefined,
        `Kit lots (${state.payload.kitLots.length}): ${
          state.payload.kitLots.length > 0
            ? state.payload.kitLots.join(", ")
            : "(none)"
        }`,
      ),
    );
    summary.appendChild(
      el(
        "p",
        undefined,
        `Substitutions (${state.payload.substitutions.length}): ${
          state.payload.substitutions.length > 0
            ? state.payload.substitutions
                .map((s) => `${s.planned} -> ${s.actual}`)
                .join("; ")
            : "(none)"
        }`,
      ),
    );
    card.appendChild(summary);

    // Manual unverified entry
    const manualSec = el("div", "dc-scan-banner");
    manualSec.setAttribute("data-scan-manual-section", "true");
    manualSec.appendChild(el("h3", undefined, "Manual Unverified Entry"));
    const manualRow = el("div", "dc-scan-row");

    const manualKindSelect = el("select");
    manualKindSelect.setAttribute("data-scan-manual-kind", "true");
    for (const [val, label] of [
      ["dialyzer", "Dialyzer"],
      ["kit_lot", "Kit lot"],
      ["substitution", "Substitution"],
    ] as const) {
      const opt = el("option", undefined, label);
      opt.value = val;
      if (val === state.manualKind) opt.selected = true;
      manualKindSelect.appendChild(opt);
    }
    manualKindSelect.value = state.manualKind;
    manualKindSelect.addEventListener(
      "change",
      () => {
        state.manualKind =
          manualKindSelect.value as ManualUnverifiedEntry["kind"];
      },
      { signal },
    );
    manualRow.appendChild(manualKindSelect);

    const manualValInput = el("input");
    manualValInput.type = "text";
    manualValInput.value = state.manualValue;
    manualValInput.setAttribute("data-scan-manual-value", "true");
    manualValInput.addEventListener(
      "input",
      () => {
        state.manualValue = manualValInput.value;
      },
      { signal },
    );
    manualRow.appendChild(manualValInput);

    const manualReasonInput = el("input");
    manualReasonInput.type = "text";
    manualReasonInput.value = state.manualReason;
    manualReasonInput.setAttribute("data-scan-manual-reason", "true");
    manualReasonInput.addEventListener(
      "input",
      () => {
        state.manualReason = manualReasonInput.value;
      },
      { signal },
    );
    manualRow.appendChild(manualReasonInput);

    const manualAddBtn = el("button", "dc-scan-btn", "Add manual unverified");
    manualAddBtn.type = "button";
    manualAddBtn.setAttribute("data-scan-manual-add", "true");
    manualAddBtn.addEventListener(
      "click",
      () => {
        const val = state.manualValue.trim();
        if (!val) return;
        state.payload.manualUnverifiedEntries.push({
          kind: state.manualKind,
          value: val,
          reason: state.manualReason.trim() || "unreadable_barcode",
        });
        state.manualValue = "";
        state.manualReason = "";
        markPayloadEdited();
        render();
      },
      { signal },
    );
    manualRow.appendChild(manualAddBtn);
    manualSec.appendChild(manualRow);

    if (state.payload.manualUnverifiedEntries.length > 0) {
      const mList = el("ul", "dc-scan-list");
      for (const entry of state.payload.manualUnverifiedEntries) {
        mList.appendChild(
          el(
            "li",
            undefined,
            `[UNVERIFIED] ${entry.kind}: ${entry.value} (${entry.reason})`,
          ),
        );
      }
      manualSec.appendChild(mList);
    }
    card.appendChild(manualSec);

    // Distinct BYO verification step
    const byoSec = el("div", "dc-scan-banner");
    byoSec.setAttribute("data-scan-byo-section", "true");
    byoSec.appendChild(el("h3", undefined, "BYO Verification Step"));

    const byoToggleLabel = el("label");
    const byoToggle = el("input");
    byoToggle.type = "checkbox";
    byoToggle.checked = state.payload.byoVerification.enabled;
    byoToggle.setAttribute("data-scan-byo-toggle", "true");
    byoToggle.addEventListener(
      "change",
      () => {
        state.payload.byoVerification.enabled = byoToggle.checked;
        if (!byoToggle.checked) {
          state.payload.byoVerification.verifiedByStaff = false;
        }
        markPayloadEdited();
        render();
      },
      { signal },
    );
    byoToggleLabel.appendChild(byoToggle);
    byoToggleLabel.appendChild(
      doc.createTextNode(" Patient brought own consumable (BYO)"),
    );
    byoSec.appendChild(byoToggleLabel);

    if (state.payload.byoVerification.enabled) {
      const byoControls = el("div", "dc-scan-row");
      byoControls.style.marginTop = "8px";

      const byoLabelInput = el("input");
      byoLabelInput.type = "text";
      byoLabelInput.value = state.payload.byoVerification.labelRef;
      byoLabelInput.setAttribute("data-scan-byo-label", "true");
      byoLabelInput.addEventListener(
        "input",
        () => {
          state.payload.byoVerification.labelRef = byoLabelInput.value;
          markPayloadEdited();
          renderRequestStatusOnly();
        },
        { signal },
      );
      byoControls.appendChild(byoLabelInput);

      const byoVerifyLabel = el("label");
      const byoVerify = el("input");
      byoVerify.type = "checkbox";
      byoVerify.checked = state.payload.byoVerification.verifiedByStaff;
      byoVerify.setAttribute("data-scan-byo-verified", "true");
      byoVerify.addEventListener(
        "change",
        () => {
          state.payload.byoVerification.verifiedByStaff = byoVerify.checked;
          markPayloadEdited();
          renderRequestStatusOnly();
        },
        { signal },
      );
      byoVerifyLabel.appendChild(byoVerify);
      byoVerifyLabel.appendChild(
        doc.createTextNode(" Staff visual BYO verification completed"),
      );
      byoControls.appendChild(byoVerifyLabel);
      byoSec.appendChild(byoControls);
    }
    card.appendChild(byoSec);

    // Submit & Retry controls
    const submitRow = el("div", "dc-scan-row");
    const submitBtn = el(
      "button",
      "dc-scan-btn dc-scan-btn-primary",
      state.busySubmit
        ? "Submitting..."
        : state.canRetryTimeout
          ? "Retry submit (same request ID)"
          : "Submit scan payload",
    );
    submitBtn.type = "button";
    submitBtn.setAttribute("data-scan-submit", "true");
    submitBtn.disabled = state.busySubmit;
    submitBtn.addEventListener("click", () => void runSubmit(), { signal });
    submitRow.appendChild(submitBtn);

    const reqInfo = el(
      "span",
      undefined,
      `Active request ID: ${state.currentRequestId ?? "(new on submit)"}`,
    );
    reqInfo.setAttribute("data-scan-request-id", state.currentRequestId ?? "");
    submitRow.appendChild(reqInfo);
    card.appendChild(submitRow);

    if (state.submitError) {
      const errBanner = el(
        "div",
        "dc-scan-banner dc-scan-banner-warn",
        `Submission error: ${state.submitError}. Retry reuses request ID ${state.currentRequestId ?? ""}.`,
      );
      errBanner.setAttribute("data-scan-submit-error", "true");
      card.appendChild(errBanner);
    }

    return card;
  }

  function renderRequestStatusOnly(): void {
    const reqEl = (
      root as unknown as { querySelector?: (s: string) => HTMLElement | null }
    ).querySelector?.("[data-scan-request-id]");
    if (reqEl) {
      reqEl.setAttribute("data-scan-request-id", state.currentRequestId ?? "");
      reqEl.textContent = `Active request ID: ${
        state.currentRequestId ?? "(new on submit)"
      }`;
    }
  }

  function buildReceiptsCard(): HTMLElement {
    const card = el("section", "dc-scan-card");
    card.setAttribute("data-scan-receipts", "true");
    card.appendChild(el("h2", undefined, "Server Receipts"));

    if (state.receipts.length === 0) {
      card.appendChild(
        el(
          "p",
          undefined,
          "No receipts yet. Server determines compliance, acceptance, and stock effects.",
        ),
      );
      return card;
    }

    const list = el("ul", "dc-scan-list");
    for (const receipt of state.receipts) {
      const li = el("li", "dc-scan-item");
      li.setAttribute("data-receipt-id", receipt.requestId);
      li.setAttribute("data-receipt-status", receipt.status);

      const left = el("div");
      const title = el("strong", undefined, receipt.requestId);
      left.appendChild(title);
      if (receipt.reason) {
        left.appendChild(el("div", undefined, receipt.reason));
      }
      if (receipt.duplicateOfRequestId) {
        left.appendChild(
          el("div", undefined, `Duplicate of: ${receipt.duplicateOfRequestId}`),
        );
      }
      li.appendChild(left);

      const right = el("div", "dc-scan-row");
      const badge = el(
        "span",
        `dc-scan-badge dc-scan-badge-${receipt.status}`,
        receipt.status,
      );
      right.appendChild(badge);

      const lookupBtn = el(
        "button",
        "dc-scan-btn",
        state.busyLookupId === receipt.requestId ? "Checking..." : "Lookup",
      );
      lookupBtn.type = "button";
      lookupBtn.setAttribute("data-receipt-lookup", receipt.requestId);
      lookupBtn.disabled = state.busyLookupId === receipt.requestId;
      lookupBtn.addEventListener(
        "click",
        () => void runLookup(receipt.requestId),
        { signal },
      );
      right.appendChild(lookupBtn);

      li.appendChild(right);
      list.appendChild(li);
    }
    card.appendChild(list);
    return card;
  }

  function render(): void {
    if (disposed) return;

    const style = el("style", undefined, SCAN_STYLES);
    const shell = el("div", "dc-scan");
    const grid = el("div", "dc-scan-grid");
    grid.appendChild(buildScannerCard());
    grid.appendChild(buildReceiptsCard());
    shell.appendChild(grid);

    root.replaceChildren(style, shell);
  }

  render();

  return () => {
    if (disposed) return;
    disposed = true;
    submitSeq += 1;
    lookupSeq += 1;
    controller.abort();
    root.replaceChildren();
  };
}
