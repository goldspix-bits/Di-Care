import assert from "node:assert/strict";
import test from "node:test";
import { createScanFixtureOperations } from "./fixture.ts";
import { mountScan } from "./scan.ts";
import type { ScanPayload, ScanReceipt } from "./types.ts";

type Listener = (event: unknown) => void;

class FakeNode {
  nodeType = 3;
  private _text = "";
  parentNode: FakeElement | null = null;
  get textContent(): string {
    return this._text;
  }
  set textContent(v: string) {
    this._text = String(v);
  }
}

class FakeElement {
  nodeType = 1;
  tagName: string;
  ownerDocument: FakeDocument;
  parentNode: FakeElement | null = null;
  children: Array<FakeElement | FakeNode> = [];
  attributes = new Map<string, string>();
  style: Record<string, string> = {};
  className = "";
  type = "";
  value = "";
  checked = false;
  selected = false;
  disabled = false;
  focused = false;
  private _text = "";
  private listeners = new Map<string, Set<Listener>>();

  constructor(tagName: string, ownerDocument: FakeDocument) {
    this.tagName = tagName.toUpperCase();
    this.ownerDocument = ownerDocument;
  }

  get textContent(): string {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent ?? "").join("");
  }

  set textContent(v: string) {
    this.children = [];
    this._text = String(v ?? "");
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, String(value));
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  appendChild<T extends FakeElement | FakeNode>(child: T): T {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  replaceChildren(...nodes: Array<FakeElement | FakeNode>): void {
    this.children = [];
    this._text = "";
    for (const n of nodes) {
      this.appendChild(n);
    }
  }

  addEventListener(
    type: string,
    listener: Listener,
    options?: { signal?: AbortSignal },
  ): void {
    if (options?.signal?.aborted) return;
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(listener);
    options?.signal?.addEventListener(
      "abort",
      () => {
        set?.delete(listener);
      },
      { once: true },
    );
  }

  dispatchEvent(event: { type: string; key?: string }): void {
    const set = this.listeners.get(event.type);
    if (!set) return;
    for (const fn of [...set]) {
      fn({
        preventDefault: () => {},
        ...event,
        target: this,
        currentTarget: this,
      });
    }
  }

  click(): void {
    if (this.disabled) return;
    if (this.tagName === "INPUT" && this.type === "checkbox") {
      this.checked = !this.checked;
      this.dispatchEvent({ type: "change" });
      return;
    }
    this.dispatchEvent({ type: "click" });
  }

  focus(): void {
    this.focused = true;
    this.ownerDocument.activeElement = this;
  }

  querySelector(selector: string): FakeElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector: string): FakeElement[] {
    const results: FakeElement[] = [];
    const attrMatch = /^\[([^=\]]+)(?:="([^"]*)")?\]$/.exec(selector);
    const visit = (node: FakeElement) => {
      for (const child of node.children) {
        if (!(child instanceof FakeElement)) continue;
        let matches = false;
        if (attrMatch) {
          const [, attr, expected] = attrMatch;
          const actual = child.getAttribute(attr);
          matches =
            expected !== undefined ? actual === expected : actual !== null;
        } else {
          matches = child.tagName.toLowerCase() === selector.toLowerCase();
        }
        if (matches) results.push(child);
        visit(child);
      }
    };
    visit(this);
    return results;
  }
}

class FakeDocument {
  activeElement: FakeElement | null = null;
  createElement(tag: string): FakeElement {
    return new FakeElement(tag, this);
  }
  createTextNode(text: string): FakeNode {
    const n = new FakeNode();
    n.textContent = text;
    return n;
  }
}

function createRoot(): { doc: FakeDocument; root: HTMLElement } {
  const doc = new FakeDocument();
  return {
    doc,
    root: doc.createElement("div") as unknown as HTMLElement,
  };
}

function fakeRoot(root: HTMLElement): FakeElement {
  return root as unknown as FakeElement;
}

function scanBarcode(root: HTMLElement, value: string): void {
  const input = fakeRoot(root).querySelector(
    '[data-scan-barcode-input="true"]',
  );
  assert.ok(input);
  input.value = value;
  input.dispatchEvent({ type: "keydown", key: "Enter" });
}

test("scanner captures dialyzer, kit lots, substitutions, manual unverified, and BYO verification", async () => {
  const { doc, root } = createRoot();
  let capturedPayload: ScanPayload | null = null;
  const dispose = mountScan(
    root,
    createScanFixtureOperations({
      submit: async ({ requestId, payload }) => {
        capturedPayload = payload;
        return { requestId, status: "saved" };
      },
    }),
  );

  const el = fakeRoot(root);
  // Dialyzer serial via Enter + focus recovery
  scanBarcode(root, "DIA-001");
  assert.equal(
    doc.activeElement?.getAttribute("data-scan-barcode-input"),
    "true",
  );

  // Switch to kit_lot and scan
  const target = el.querySelector('[data-scan-target="true"]');
  assert.ok(target);
  target.value = "kit_lot";
  target.dispatchEvent({ type: "change" });
  scanBarcode(root, "LOT-101");

  // Switch to substitution and scan actual component
  el.querySelector('[data-scan-target="true"]')!.value = "substitution";
  el.querySelector('[data-scan-target="true"]')?.dispatchEvent({
    type: "change",
  });
  scanBarcode(root, "ALT_DIALYZER");

  // Manual unverified entry
  el.querySelector('[data-scan-manual-value="true"]')!.value = "MAN-LOT-9";
  el.querySelector('[data-scan-manual-value="true"]')?.dispatchEvent({
    type: "input",
  });
  el.querySelector('[data-scan-manual-reason="true"]')!.value = "smudged_label";
  el.querySelector('[data-scan-manual-reason="true"]')?.dispatchEvent({
    type: "input",
  });
  el.querySelector('[data-scan-manual-add="true"]')?.click();

  // Distinct BYO verification step
  el.querySelector('[data-scan-byo-toggle="true"]')?.click();
  el.querySelector('[data-scan-byo-label="true"]')!.value = "BYO-BAG-7";
  el.querySelector('[data-scan-byo-label="true"]')?.dispatchEvent({
    type: "input",
  });
  el.querySelector('[data-scan-byo-verified="true"]')?.click();

  // Focus recovery button restores focus to scanner input
  doc.activeElement = null;
  el.querySelector('[data-scan-focus-recover="true"]')?.click();
  const activeAfterRecover = doc.activeElement as FakeElement | null;
  assert.equal(
    activeAfterRecover?.getAttribute("data-scan-barcode-input"),
    "true",
  );

  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));

  const submitted = capturedPayload as ScanPayload | null;
  assert.ok(submitted);
  assert.equal(submitted.dialyzerSerial, "DIA-001");
  assert.deepEqual(submitted.kitLots, ["LOT-101"]);
  assert.deepEqual(submitted.substitutions, [
    { planned: "STD_DIALYZER", actual: "ALT_DIALYZER" },
  ]);
  assert.deepEqual(submitted.manualUnverifiedEntries, [
    { kind: "kit_lot", value: "MAN-LOT-9", reason: "smudged_label" },
  ]);
  assert.deepEqual(submitted.byoVerification, {
    enabled: true,
    verifiedByStaff: true,
    labelRef: "BYO-BAG-7",
  });
  assert.equal(
    el
      .querySelector("[data-receipt-status]")
      ?.getAttribute("data-receipt-status"),
    "saved",
  );

  dispose();
});

test("duplicate scans surface notice and server rejected receipt without local compliance inference", async () => {
  const { root } = createRoot();
  const dispose = mountScan(
    root,
    createScanFixtureOperations({
      submit: async ({ requestId }) => ({
        requestId,
        status: "rejected",
        reason: "duplicate_kit_lot",
        duplicateOfRequestId: "syn-req-0",
      }),
    }),
  );

  const el = fakeRoot(root);
  el.querySelector('[data-scan-target="true"]')!.value = "kit_lot";
  el.querySelector('[data-scan-target="true"]')?.dispatchEvent({
    type: "change",
  });
  scanBarcode(root, "LOT-DUP");
  scanBarcode(root, "LOT-DUP");

  assert.match(
    el.querySelector('[data-scan-duplicate-notice="true"]')?.textContent ?? "",
    /Duplicate scan detected/,
  );

  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el
      .querySelector("[data-receipt-status]")
      ?.getAttribute("data-receipt-status"),
    "rejected",
  );

  dispose();
});

test("timeout reuses same opaque request ID for identical payload and rotates ID on edit", async () => {
  const { root } = createRoot();
  const seenIds: string[] = [];
  let attempt = 0;

  const dispose = mountScan(
    root,
    createScanFixtureOperations({
      submit: async ({ requestId }) => {
        attempt += 1;
        seenIds.push(requestId);
        if (attempt === 1) {
          throw new Error("timeout");
        }
        return { requestId, status: "saved" };
      },
    }),
  );

  const el = fakeRoot(root);
  scanBarcode(root, "DIA-TIMEOUT");

  // First submit times out -> status pending, requestId = syn-req-1
  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(seenIds[0], "syn-req-1");
  assert.equal(
    el
      .querySelector("[data-receipt-status]")
      ?.getAttribute("data-receipt-status"),
    "pending",
  );
  assert.equal(
    el
      .querySelector("[data-scan-request-id]")
      ?.getAttribute("data-scan-request-id"),
    "syn-req-1",
  );

  // Retry identical payload -> MUST reuse syn-req-1
  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(seenIds[1], "syn-req-1");
  assert.equal(
    el
      .querySelector("[data-receipt-status]")
      ?.getAttribute("data-receipt-status"),
    "saved",
  );

  // Edit payload -> MUST generate a new request ID (syn-req-2)
  scanBarcode(root, "DIA-EDITED");
  assert.equal(
    el
      .querySelector("[data-scan-request-id]")
      ?.getAttribute("data-scan-request-id"),
    "",
  );
  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(seenIds[2], "syn-req-2");

  dispose();
});

test("receipt lookup updates pending receipt and dispose prevents stale async repopulation", async () => {
  const { root } = createRoot();
  let resolveSlowLookup: ((r: ScanReceipt) => void) | undefined;

  const dispose = mountScan(
    root,
    createScanFixtureOperations({
      submit: async ({ requestId }) => ({ requestId, status: "pending" }),
      lookupReceipt: ({ requestId }) =>
        new Promise<ScanReceipt>((resolve) => {
          resolveSlowLookup = resolve;
          void requestId;
        }),
    }),
  );

  const el = fakeRoot(root);
  scanBarcode(root, "DIA-LOOKUP");
  el.querySelector('[data-scan-submit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el
      .querySelector("[data-receipt-status]")
      ?.getAttribute("data-receipt-status"),
    "pending",
  );

  el.querySelector('[data-receipt-lookup="syn-req-1"]')?.click();
  dispose();
  assert.equal(el.children.length, 0);

  resolveSlowLookup?.({ requestId: "syn-req-1", status: "saved" });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(el.children.length, 0);
});

test("scanned text is rendered via textContent without HTML injection", async () => {
  const { root } = createRoot();
  const dispose = mountScan(root, createScanFixtureOperations());

  scanBarcode(root, "<img src=x onerror=alert(1)>");
  const el = fakeRoot(root);
  assert.equal(el.querySelectorAll("img").length, 0);
  assert.match(
    el.querySelector('[data-scan-summary="true"]')?.textContent ?? "",
    /<img src=x onerror=alert\(1\)>/,
  );

  dispose();
});
