import assert from "node:assert/strict";
import test from "node:test";
import {
  FIXTURE_HEADER,
  PRIOR_GOOD_IMPORT,
  SIX_VALID_ROWS_CSV,
  createRosterFixtureOperations,
} from "./fixture.ts";
import { mountRoster } from "./roster.ts";
import type { ScopedPreview, StartResult } from "./types.ts";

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
  accept = "";
  value = "";
  checked = false;
  selected = false;
  disabled = false;
  files: Array<{ name: string; text: () => Promise<string> }> | null = null;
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

  dispatchEvent(event: {
    type: string;
    key?: string;
    preventDefault?: () => void;
  }): void {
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

function createRoot(): HTMLElement {
  const doc = new FakeDocument();
  return doc.createElement("div") as unknown as HTMLElement;
}

function fakeRoot(root: HTMLElement): FakeElement {
  return root as unknown as FakeElement;
}

async function uploadCsv(
  root: HTMLElement,
  fileName: string,
  content: string,
): Promise<void> {
  const input = fakeRoot(root).querySelector('[data-roster-file="true"]');
  assert.ok(input, "file input should exist");
  input.files = [{ name: fileName, text: async () => content }];
  input.dispatchEvent({ type: "change" });
  await new Promise((resolve) => setTimeout(resolve, 0));
}

test("six valid rows preview identically twice and commit", async () => {
  const root = createRoot();
  const dispose = mountRoster(root, createRosterFixtureOperations());

  await uploadCsv(root, "roster1.csv", SIX_VALID_ROWS_CSV);
  const el = fakeRoot(root);
  assert.equal(
    el
      .querySelector("[data-stat-expected]")
      ?.getAttribute("data-stat-expected"),
    "6",
  );
  assert.equal(
    el
      .querySelector("[data-stat-accepted]")
      ?.getAttribute("data-stat-accepted"),
    "6",
  );
  assert.equal(
    el
      .querySelector("[data-stat-duplicates]")
      ?.getAttribute("data-stat-duplicates"),
    "0",
  );
  assert.equal(
    el
      .querySelector("[data-stat-rejected]")
      ?.getAttribute("data-stat-rejected"),
    "0",
  );

  await uploadCsv(root, "roster2.csv", SIX_VALID_ROWS_CSV);
  assert.equal(
    el
      .querySelector("[data-stat-expected]")
      ?.getAttribute("data-stat-expected"),
    "6",
  );
  assert.equal(
    el
      .querySelector("[data-stat-accepted]")
      ?.getAttribute("data-stat-accepted"),
    "6",
  );

  el.querySelector('[data-roster-commit="true"]')?.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.match(
    el.querySelector('[data-roster-action-notice="true"]')?.textContent ?? "",
    /Committed 6 accepted booking/,
  );

  dispose();
});

test("conflicting duplicate, wrong site, and malformed date show distinct rejected lines with field errors", async () => {
  const root = createRoot();
  const dispose = mountRoster(root, createRosterFixtureOperations());

  const badCsv = [
    FIXTURE_HEADER,
    "B1,SYN_SITE,2026-12-19,A,P1,SYN_SERVICE,SYN_PAYER",
    "B1,SYN_SITE,2026-12-19,A,P2,SYN_SERVICE,SYN_PAYER",
    "B2,OTHER_SITE,2026-12-19,A,P3,SYN_SERVICE,SYN_PAYER",
    "B3,SYN_SITE,19/12/2026,A,P4,SYN_SERVICE,SYN_PAYER",
    "B4,SYN_SITE,2026-12-19,A,P5,SYN_SERVICE,SYN_PAYER",
    "B4,SYN_SITE,2026-12-19,A,P5,SYN_SERVICE,SYN_PAYER",
  ].join("\n");

  await uploadCsv(root, "mixed.csv", badCsv);
  const el = fakeRoot(root);
  assert.equal(
    el
      .querySelector("[data-stat-expected]")
      ?.getAttribute("data-stat-expected"),
    "6",
  );
  assert.equal(
    el
      .querySelector("[data-stat-accepted]")
      ?.getAttribute("data-stat-accepted"),
    "1",
  );
  assert.equal(
    el
      .querySelector("[data-stat-duplicates]")
      ?.getAttribute("data-stat-duplicates"),
    "1",
  );
  assert.equal(
    el
      .querySelector("[data-stat-rejected]")
      ?.getAttribute("data-stat-rejected"),
    "4",
  );

  const rejectedLines = el.querySelectorAll("[data-rejected-line]");
  assert.equal(rejectedLines.length, 4);
  assert.match(
    rejectedLines[0].textContent,
    /Line 2: conflicting_duplicate \(source_booking_id\)/,
  );
  assert.match(
    rejectedLines[1].textContent,
    /Line 3: conflicting_duplicate \(source_booking_id\)/,
  );
  assert.match(
    rejectedLines[2].textContent,
    /Line 4: wrong_site \(site_code\)/,
  );
  assert.match(
    rejectedLines[3].textContent,
    /Line 5: invalid_service_date \(service_date\)/,
  );
  assert.match(
    el.querySelector('[data-roster-duplicates="true"]')?.textContent ?? "",
    /7/,
  );

  dispose();
});

test("failed preview stays separate from prior import and recovers via file replacement", async () => {
  const root = createRoot();
  const dispose = mountRoster(root, createRosterFixtureOperations());

  await uploadCsv(root, "bad.csv", "bad,header\n1,2");
  const el = fakeRoot(root);
  assert.match(
    el.querySelector('[data-roster-preview-error="true"]')?.textContent ?? "",
    /invalid_header/,
  );
  assert.match(
    el.querySelector('[data-roster-last-import="true"]')?.textContent ?? "",
    new RegExp(PRIOR_GOOD_IMPORT.id),
  );

  await uploadCsv(root, "fixed.csv", SIX_VALID_ROWS_CSV);
  assert.equal(el.querySelector('[data-roster-preview-error="true"]'), null);
  assert.equal(
    el
      .querySelector("[data-stat-accepted]")
      ?.getAttribute("data-stat-accepted"),
    "6",
  );

  dispose();
});

test("unknown, stale, and held disable start; missing ABHA does not block; ending session is separate", async () => {
  const root = createRoot();
  const dispose = mountRoster(root, createRosterFixtureOperations());
  await uploadCsv(root, "roster.csv", SIX_VALID_ROWS_CSV);
  const el = fakeRoot(root);

  // B1 is ready with missing ABHA -> confirm and start should succeed
  assert.equal(
    el
      .querySelector('[data-roster-abha="missing"]')
      ?.getAttribute("data-roster-abha"),
    "missing",
  );
  const confirm = el.querySelector('[data-roster-confirm="true"]');
  assert.ok(confirm);
  confirm.click();
  const startBtn = el.querySelector('[data-roster-start="true"]');
  assert.ok(startBtn);
  assert.equal(startBtn.disabled, false);
  startBtn.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el
      .querySelector("[data-roster-selected-state]")
      ?.getAttribute("data-roster-selected-state"),
    "active",
  );

  // Unknown (B2), Stale (B3), Held (B4) all disable Start even when confirmed
  for (const [id, expectedState] of [
    ["B2", "unknown"],
    ["B3", "stale"],
    ["B4", "held"],
  ] as const) {
    el.querySelector(`[data-booking-id="${id}"]`)?.click();
    assert.equal(
      el
        .querySelector("[data-roster-selected-state]")
        ?.getAttribute("data-roster-selected-state"),
      expectedState,
    );
    el.querySelector('[data-roster-confirm="true"]')?.click();
    assert.equal(
      el.querySelector('[data-roster-start="true"]')?.disabled,
      true,
    );
  }

  // B5 is active -> end existing session separately with outcome selector
  el.querySelector('[data-booking-id="B5"]')?.click();
  const select = el.querySelector('[data-roster-outcome-select="true"]');
  assert.ok(select);
  select.value = "terminated_early";
  select.dispatchEvent({ type: "change" });
  const endBtn = el.querySelector('[data-roster-end-session="true"]');
  assert.ok(endBtn);
  assert.equal(endBtn.disabled, false);
  endBtn.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el
      .querySelector("[data-roster-recorded-outcome]")
      ?.getAttribute("data-roster-recorded-outcome"),
    "terminated_early",
  );

  dispose();
});

test("delayed previous response after switch is ignored and keyboard navigation works", async () => {
  const root = createRoot();
  let resolveSlowPreview: ((v: ScopedPreview) => void) | undefined;
  let resolveSlowStart: ((v: StartResult) => void) | undefined;
  let previewCalls = 0;

  const baseOps = createRosterFixtureOperations();
  const dispose = mountRoster(
    root,
    createRosterFixtureOperations({
      preview: (input) => {
        previewCalls += 1;
        if (previewCalls === 1) {
          return new Promise<ScopedPreview>((resolve) => {
            resolveSlowPreview = resolve;
          });
        }
        return baseOps.preview(input);
      },
      start: () =>
        new Promise<StartResult>((resolve) => {
          resolveSlowStart = resolve;
        }),
    }),
  );

  // Start slow preview 1, then immediately replace with fast preview 2
  const el = fakeRoot(root);
  const input = el.querySelector('[data-roster-file="true"]');
  assert.ok(input);
  input.files = [{ name: "slow.csv", text: async () => SIX_VALID_ROWS_CSV }];
  input.dispatchEvent({ type: "change" });
  await new Promise((resolve) => setTimeout(resolve, 0));

  await uploadCsv(root, "fast.csv", SIX_VALID_ROWS_CSV);
  assert.equal(
    el.querySelector('[data-roster-filename="true"]')?.textContent,
    "Selected file: fast.csv",
  );

  // Resolve slow preview 1 with empty/different data — must be ignored
  const slowResult = await baseOps.preview({
    fileName: "slow.csv",
    content: `${FIXTURE_HEADER}\nB99,SYN_SITE,2026-12-19,A,P99,SYN_SERVICE,SYN_PAYER`,
  });
  resolveSlowPreview?.(slowResult);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el.querySelector('[data-roster-filename="true"]')?.textContent,
    "Selected file: fast.csv",
  );
  assert.equal(
    el
      .querySelector("[data-stat-accepted]")
      ?.getAttribute("data-stat-accepted"),
    "6",
  );

  // Keyboard navigation ArrowDown from B1 -> B2, then ArrowUp -> B1
  const b1 = el.querySelector('[data-booking-id="B1"]');
  assert.ok(b1);
  b1.dispatchEvent({ type: "keydown", key: "ArrowDown" });
  assert.equal(
    el.querySelector('[data-booking-id="B2"]')?.getAttribute("aria-selected"),
    "true",
  );
  el.querySelector('[data-booking-id="B2"]')?.dispatchEvent({
    type: "keydown",
    key: "ArrowUp",
  });
  assert.equal(
    el.querySelector('[data-booking-id="B1"]')?.getAttribute("aria-selected"),
    "true",
  );

  // Start B1 (slow), then switch to B6 before B1 resolves -> slow start must not mutate B1/B6
  el.querySelector('[data-roster-confirm="true"]')?.click();
  el.querySelector('[data-roster-start="true"]')?.click();
  el.querySelector('[data-booking-id="B6"]')?.click();
  resolveSlowStart?.({ sessionId: "STALE-SES", status: "active" });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(
    el
      .querySelector('[data-booking-id="B1"]')
      ?.querySelector("[data-booking-readiness]")
      ?.getAttribute("data-booking-readiness"),
    "ready",
  );

  dispose();
});

test("dispose clears visible state and prevents stale async results from repopulating it", async () => {
  const root = createRoot();
  let resolvePreview: ((v: ScopedPreview) => void) | undefined;
  const baseOps = createRosterFixtureOperations();

  const dispose = mountRoster(
    root,
    createRosterFixtureOperations({
      preview: () =>
        new Promise<ScopedPreview>((resolve) => {
          resolvePreview = resolve;
        }),
    }),
  );

  const el = fakeRoot(root);
  const input = el.querySelector('[data-roster-file="true"]');
  assert.ok(input);
  input.files = [{ name: "pending.csv", text: async () => SIX_VALID_ROWS_CSV }];
  input.dispatchEvent({ type: "change" });
  await new Promise((resolve) => setTimeout(resolve, 0));

  dispose();
  assert.equal(el.children.length, 0);

  resolvePreview?.(
    await baseOps.preview({
      fileName: "pending.csv",
      content: SIX_VALID_ROWS_CSV,
    }),
  );
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(el.children.length, 0);
});

test("imported text is rendered with textContent without HTML injection", async () => {
  const root = createRoot();
  const dispose = mountRoster(root, createRosterFixtureOperations());

  const xssCsv = `${FIXTURE_HEADER}\n<img src=x onerror=alert(1)>,SYN_SITE,2026-12-19,A,P1,SYN_SERVICE,SYN_PAYER`;
  await uploadCsv(root, "xss.csv", xssCsv);

  const el = fakeRoot(root);
  assert.equal(el.querySelectorAll("img").length, 0);
  assert.match(
    el.querySelector("[data-booking-id]")?.textContent ?? "",
    /<img src=x onerror=alert\(1\)>/,
  );

  dispose();
});
