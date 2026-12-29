// A scanner sends a whole code at once or key by key within a few milliseconds.
const HAND_GAP = 50;

/**
 * Tells whether a code was typed or pasted instead of scanned.
 *
 * Only this screen can know it. It stops a mistake, not somebody who sends requests
 * of their own.
 */
export function watchTyping(now: () => number = () => performance.now()) {
  let gaps: number[] = [];
  let last: number | null = null;
  let length = 0;
  let byHand = false;
  return {
    changed(value: string, inputType = ""): void {
      const at = now();
      const less = inputType.startsWith("delete");
      // A new code replaces the last one. What is left of one is still the old one.
      if (!value || length === 0 || (value.length === 1 && !less)) {
        gaps = [];
        byHand = false;
        length = 0;
        last = null;
      }
      // A scanner only inserts text. Undo, paste and drop come from somebody.
      if (/^(history|insertFrom|insertReplacement)/.test(inputType))
        byHand = true;
      else if (value.length > 0 && value.length < length) byHand = true;
      else if (last !== null && value.length === length + 1)
        gaps.push(at - last);
      last = at;
      length = value.length;
    },
    byHand(): boolean {
      const slow = gaps.filter((gap) => gap > HAND_GAP).length;
      // One slow key can also be a busy tablet, unless the code is very short.
      const few = gaps.length > 3 ? 1 : 0;
      return byHand || (slow > few && slow * 2 >= gaps.length);
    },
  };
}
