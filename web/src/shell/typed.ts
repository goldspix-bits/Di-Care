/** Both parts of a decimal number, without the zeros that say nothing. */
const parts = (value: string): [string, string] | null => {
  const found = /^0*(\d*)(?:\.(\d*?)0*)?$/.exec(value.trim());
  return found && [found[1] ?? "", found[2] ?? ""];
};
/** Exactly, as the server compares them. Rounding could make two values equal. */
export function above(value: string, limit: string): boolean {
  const [one, other] = [parts(value), parts(limit)];
  if (!one || !other) return Number(value) > Number(limit);
  if (one[0].length !== other[0].length) return one[0].length > other[0].length;
  return one[0] === other[0] ? one[1] > other[1] : one[0] > other[0];
}
type Entry = { captured_at: string; known_holds?: string[] };

/**
 * When each value of a reading was first typed, and the last stops that were known then.
 * Spelling it in another way, or saving it later, does not make it a newer reading. An
 * empty field begins a new one.
 */
export function createTyped(now: () => number, holds: () => string[]) {
  const first = new Map<string, Entry>();
  let edits = 0;
  let pending = false;
  const key = (value: string): string =>
    parts(value)?.join(".") ?? value.trim();
  const entry = (): Entry => {
    const known_holds = [...new Set(holds())];
    return {
      captured_at: new Date(now()).toISOString(),
      ...(known_holds.length && { known_holds }),
    };
  };
  return {
    /** Call it for every change of the form, with the value that stands in it then. */
    note(value: string): void {
      edits += 1;
      // What is entered while another one is being saved is a new reading.
      if (!value.trim() || pending) first.clear();
      pending = false;
      if (value.trim() && !first.has(key(value)))
        first.set(key(value), entry());
    },
    /**
     * Call it when a save begins, and its result when the save ends. That says whether
     * the form still holds what was stored, so that it can be emptied.
     */
    saving(): (stored: boolean) => boolean {
      const mine = (edits += 1);
      pending = true;
      return (stored) => {
        if (edits !== mine) return false;
        pending = false;
        if (stored) first.clear();
        return stored;
      };
    },
    of: (value: string): Entry =>
      first.get(key(value)) ?? [...first.values()][0] ?? entry(),
  };
}
