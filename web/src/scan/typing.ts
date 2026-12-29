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
      // A new code replaces the last one.
      if (value.length <= 1 || length === 0) {
        gaps = [];
        byHand = false;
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
      // One slow key can also be a busy tablet.
      return byHand || (slow > 1 && slow * 2 >= gaps.length);
    },
  };
}
