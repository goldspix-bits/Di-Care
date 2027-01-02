// A scanner sends a whole code at once or key by key within a few milliseconds.
const HAND_GAP = 50;
/**
 * Tells whether a code was typed or pasted instead of scanned.
 *
 * Only this screen can know it. It stops a mistake, not somebody who sends requests
 * of their own.
 */
export function watchTyping(now = () => performance.now()) {
    let last = null;
    let key = null;
    let before = "";
    let byHand = false;
    return {
        /** A key went down. A busy tablet tells it later, with the time it happened. */
        pressed(at) {
            key = at;
        },
        changed(value, inputType = "") {
            const at = key ?? now();
            key = null;
            const less = inputType.startsWith("delete");
            // A new code replaces the last one. What is left of one is still the old one.
            if (!value || !before || (value.length === 1 && !less)) {
                byHand = false;
                before = "";
                last = null;
            }
            // A scanner only adds plain text at the end. Paste, undo and what an on-screen
            // keyboard composes come from somebody.
            if (!(less || ["", "insertText"].includes(inputType)) ||
                !value.startsWith(before))
                byHand = true;
            // A busy tablet can be slow as well. Then somebody scans the code again.
            else if (last !== null && value !== before && at - last > HAND_GAP)
                byHand = true;
            last = at;
            before = value;
        },
        // Nothing tells whether one character came from a scanner.
        byHand: () => byHand || before.length === 1,
    };
}
