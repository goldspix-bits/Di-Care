import assert from "node:assert/strict";
import test from "node:test";

const { keepFocus } = await import("./focus.ts");

function field(selection: [number, number] | null) {
  return {
    disabled: false,
    selectionStart: selection?.[0] ?? null,
    selectionEnd: selection?.[1] ?? null,
    range: null as [number, number] | null,
    focused: false,
    getAttributeNames: () => ["data-field-amount"],
    getAttribute: () => "true",
    focus() {
      this.focused = true;
    },
    setSelectionRange(from: number, to: number) {
      this.range = [from, to];
    },
  };
}
function redraw(old: ReturnType<typeof field>, fresh = field(null)) {
  let shown = [old];
  const root = {
    ownerDocument: { activeElement: old },
    contains: () => true,
    querySelectorAll: () => shown,
  };
  keepFocus(root as unknown as HTMLElement)(() => {
    shown = [fresh];
  });
  return fresh;
}

test("a redraw keeps the focus and the selected text", () => {
  const fresh = redraw(field([0, 2]));
  assert.equal(fresh.focused, true);
  assert.deepEqual(fresh.range, [0, 2]);
});

test("a control without a selection only gets the focus", () => {
  const fresh = redraw(field(null));
  assert.equal(fresh.focused, true);
  assert.equal(fresh.range, null);
});

test("a redraw never moves the focus to the same field of another row", () => {
  const [first, second] = [field([0, 0]), field([1, 1])];
  const next = field(null);
  let rows = [first, second];
  const root = {
    ownerDocument: { activeElement: second },
    contains: () => true,
    querySelectorAll: () => rows,
  };
  const keep = keepFocus(root as unknown as HTMLElement);
  keep(() => {
    rows = [field(null), next];
  });
  assert.equal(next.focused, true);
  // The first row is gone, so nobody knows which of them it was.
  const alone = field(null);
  root.ownerDocument.activeElement = rows[1]!;
  keep(() => {
    rows = [alone];
  });
  assert.equal(alone.focused, false);
});
