import type { Names } from "../generated/client.ts";

const ID = /[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/g;
const empty: Names = { people: [], assets: [] };
let known: Names = empty;
let byId = new Map<string, string>();

/** Keep the names of the chosen place. Null forgets them. */
export function keepNames(names: Names | null): void {
  known = names ?? empty;
  byId = new Map([
    ...known.people.map((one) => [one.person_id, one.name] as const),
    ...known.assets.map((one) => [one.asset_id, one.name] as const),
  ]);
}

/** The same text, with a name in place of each number that has one. */
export function named(text: string): string {
  return byId.size ? text.replace(ID, (id) => byId.get(id) ?? id) : text;
}

/** Things in the order of their names. Bay 2 comes before bay 10. */
export function byName<Thing>(things: Thing[], id: (one: Thing) => string) {
  return [...things].sort((a, b) =>
    named(id(a)).localeCompare(named(id(b)), undefined, { numeric: true }),
  );
}

export function people(): [string, string][] {
  return known.people.map((one) => [one.person_id, one.name]);
}

export function assets(
  ...kinds: Names["assets"][number]["kind"][]
): [string, string][] {
  return known.assets
    .filter((one) => kinds.includes(one.kind))
    .map((one) => [one.asset_id, one.name]);
}
