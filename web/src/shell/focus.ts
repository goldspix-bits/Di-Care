// Views redraw everything on each change. This puts the keyboard focus back on
// the control that had it, found again by its data attribute. A control that is
// disabled while a command runs gets the focus back once it is usable. Selected text
// stays selected, so a redraw does not disturb somebody who is typing.
export function keepFocus(root: HTMLElement): (redraw: () => void) => void {
  let wanted: string | null = null;
  let selected: [number, number] | null = null;
  return (redraw) => {
    const active = root.ownerDocument.activeElement;
    if (active && root.contains(active)) {
      const name = active
        .getAttributeNames()
        .find((attribute) => attribute.startsWith("data-"));
      wanted = name
        ? `[${name}="${(active.getAttribute(name) ?? "").replace(/["\\]/g, "\\$&")}"]`
        : null;
      // Only text fields have a selection. Others answer null.
      const { selectionStart, selectionEnd } = active as HTMLInputElement;
      selected =
        selectionStart != null && selectionEnd != null
          ? [selectionStart, selectionEnd]
          : null;
    }
    redraw();
    if (!wanted) return;
    const node = root.querySelector<HTMLButtonElement & HTMLInputElement>(
      wanted,
    );
    if (!node || node.disabled) return;
    node.focus();
    if (selected) node.setSelectionRange(...selected);
    wanted = null;
  };
}
