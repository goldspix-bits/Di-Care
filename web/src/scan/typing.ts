// A scanner sends a whole code at once or key by key within a few milliseconds.
const HAND_GAP = 50;
// No tablet is that busy.
const PAUSE = 500;

/**
 * Tells whether a code was typed or pasted instead of scanned.
 *
 * Only this screen can know it. It stops a mistake, not somebody who sends requests
 * of their own.
 */
export function watchTyping(now: () => number = () => performance.now()) {
  let gaps: number[] = [];
  let last: number | null = null;
  let before = "";
  let byHand = false;
  return {
    changed(value: string, inputType = ""): void {
      const at = now();
      const less = inputType.startsWith("delete");
      // A new code replaces the last one. What is left of one is still the old one.
      if (!value || !before || (value.length === 1 && !less)) {
        gaps = [];
        byHand = false;
        before = "";
        last = null;
      }
      // A scanner only adds plain text at the end. Paste, undo and what an on-screen
      // keyboard composes come from somebody.
      if (
        !(less || ["", "insertText"].includes(inputType)) ||
        !value.startsWith(before)
      )
        byHand = true;
      else if (last !== null && value !== before) gaps.push(at - last);
      last = at;
      before = value;
    },
    byHand(): boolean {
      const slow = gaps.filter((gap) => gap > HAND_GAP).length;
      // One slow key can also be a busy tablet, unless the code is very short.
      const few = gaps.length > 3 ? 1 : 0;
      return (
        byHand ||
        // Nothing tells whether one character came from a scanner.
        before.length === 1 ||
        gaps.some((gap) => gap > PAUSE) ||
        (slow > few && slow * 2 >= gaps.length)
      );
    },
  };
}
