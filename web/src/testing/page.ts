import { registerHooks } from "node:module";

// Views import their modules by the built name. Tests run the sources directly.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier.startsWith(".") && specifier.endsWith(".js")
        ? specifier.slice(0, -3) + ".ts"
        : specifier,
      context,
    );
  },
});

type Listener = (event: unknown) => void;

export class FakeNode {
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

export class FakeElement {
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

  getAttributeNames(): string[] {
    return [...this.attributes.keys()];
  }

  contains(other: FakeElement): boolean {
    return (
      other === this ||
      this.children.some(
        (child) => child instanceof FakeElement && child.contains(other),
      )
    );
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
    inputType?: string;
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

export class FakeDocument {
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

export function createPage(): { root: HTMLElement; page: FakeElement } {
  const page = new FakeDocument().createElement("div");
  return { root: page as unknown as HTMLElement, page };
}

export async function settle(): Promise<void> {
  for (let i = 0; i < 20; i++) await Promise.resolve();
}
