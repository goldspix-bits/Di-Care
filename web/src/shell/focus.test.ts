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
  const root = {
    ownerDocument: { activeElement: old },
    contains: () => true,
    querySelector: () => fresh,
  };
  keepFocus(root as unknown as HTMLElement)(() => {});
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
