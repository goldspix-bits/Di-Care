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
/** One spelling for each number. What is no number stays as it is. */
export const plainNumber = (value: string): string =>
  parts(value)?.join(".") ?? value;
/** The same number, in whatever spelling. */
export const sameNumber = (one: string, other: string): boolean =>
  plainNumber(one) === plainNumber(other);
type Entry = { captured_at: string; known_holds?: string[] };

/**
 * When each value of a reading was first typed, and the last stops that were known then.
 * Spelling it in another way, or saving it later, does not make it a newer reading. An
 * empty field begins a new one, and so does another meter.
 */
export function createTyped(now: () => number, holds: () => string[]) {
  const first = new Map<string, Entry>();
  let owner = "";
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
    note(value: string, meter = ""): void {
      owner = value.trim() ? meter || owner : "";
      if (!value.trim()) first.clear();
      else if (!first.has(key(value))) first.set(key(value), entry());
    },
    /**
     * Whether the value was entered for another meter, so that it has to go. A value
     * that came before any meter belongs to the first one that is chosen. No meter, or
     * one whose number is not complete, decides nothing yet.
     */
    moved(meter: string): boolean {
      if (!meter) return false;
      if (!owner && first.size) owner = meter;
      if (!owner || owner === meter) return false;
      first.clear();
      owner = "";
      return true;
    },
    of(value: string, meter = ""): Entry {
      owner = meter || owner;
      return first.get(key(value)) ?? [...first.values()][0] ?? entry();
    },
  };
}
