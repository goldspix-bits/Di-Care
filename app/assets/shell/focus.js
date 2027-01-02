// Views redraw everything on each change. This puts the keyboard focus back on
// the control that had it, found again by its data attribute. A control that is
// disabled while a command runs gets the focus back once it is usable. Selected text
// stays selected, so a redraw does not disturb somebody who is typing. Rows can have
// fields of the same name. If their number changed, nobody gets the focus, because what
// is typed next would land in another row.
export function keepFocus(root) {
    let wanted = null;
    let place = [0, 1];
    let selected = null;
    return (redraw) => {
        const active = root.ownerDocument.activeElement;
        if (active && root.contains(active)) {
            const name = active
                .getAttributeNames()
                .find((attribute) => attribute.startsWith("data-"));
            wanted = name
                ? `[${name}="${(active.getAttribute(name) ?? "").replace(/["\\]/g, "\\$&")}"]`
                : null;
            if (wanted) {
                const same = Array.from(root.querySelectorAll(wanted));
                place = [same.indexOf(active), same.length];
            }
            // Only text fields have a selection. Others answer null.
            const { selectionStart, selectionEnd } = active;
            selected =
                selectionStart != null && selectionEnd != null
                    ? [selectionStart, selectionEnd]
                    : null;
        }
        redraw();
        if (!wanted)
            return;
        const found = root.querySelectorAll(wanted);
        const node = found.length === place[1] ? found[place[0]] : undefined;
        if (!node || node.disabled)
            return;
        node.focus();
        if (selected)
            node.setSelectionRange(...selected);
        wanted = null;
    };
}
