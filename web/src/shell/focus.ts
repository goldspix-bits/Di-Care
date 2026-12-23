// Views redraw everything on each change. This puts the keyboard focus back on
// the control that had it, found again by its data attribute. A control that is
// disabled while a command runs gets the focus back once it is usable.
export function keepFocus(root: HTMLElement): (redraw: () => void) => void {
  let wanted: string | null = null;
  return (redraw) => {
    const active = root.ownerDocument.activeElement;
    if (active && root.contains(active)) {
      const name = active
        .getAttributeNames()
        .find((attribute) => attribute.startsWith("data-"));
      wanted = name
        ? `[${name}="${(active.getAttribute(name) ?? "").replace(/["\\]/g, "\\$&")}"]`
        : null;
    }
    redraw();
    if (!wanted) return;
    const node = root.querySelector<HTMLButtonElement>(wanted);
    if (!node || node.disabled) return;
    node.focus();
    wanted = null;
  };
}
