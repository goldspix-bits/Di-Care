type Entry = { captured_at: string; known_holds?: string[] };

/**
 * When each value of a reading was first typed, and the last stops that were known then.
 * Spelling it in another way, or saving it later, does not make it a newer reading. An
 * empty field begins a new one.
 */
export function createTyped(now: () => number, holds: () => string[]) {
  const first = new Map<string, Entry>();
  // The same number, exactly as the server counts it. Rounding could join two values.
  const key = (value: string): string => {
    const found = /^0*(\d*)(?:\.(\d*?)0*)?$/.exec(value.trim());
    return found ? `${found[1]}.${found[2] ?? ""}` : value.trim();
  };
  const entry = (): Entry => {
    const known_holds = [...new Set(holds())];
    return {
      captured_at: new Date(now()).toISOString(),
      ...(known_holds.length && { known_holds }),
    };
  };
  return {
    note(value: string): void {
      if (!value.trim()) first.clear();
      else if (!first.has(key(value))) first.set(key(value), entry());
    },
    of: (value: string): Entry =>
      first.get(key(value)) ?? [...first.values()][0] ?? entry(),
  };
}
