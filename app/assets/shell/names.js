const ID = /[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/g;
const empty = { people: [], assets: [] };
let known = empty;
let byId = new Map();
/** Keep the names of the chosen place. Null forgets them. */
export function keepNames(names) {
    known = names ?? empty;
    byId = new Map([
        ...known.people.map((one) => [one.person_id, one.name]),
        ...known.assets.map((one) => [one.asset_id, one.name]),
    ]);
}
/** The same text, with a name in place of each number that has one. */
export function named(text) {
    return byId.size ? text.replace(ID, (id) => byId.get(id) ?? id) : text;
}
/** Things in the order of their names. Bay 2 comes before bay 10. */
export function byName(things, id) {
    return [...things].sort((a, b) => named(id(a)).localeCompare(named(id(b)), undefined, { numeric: true }));
}
export function people() {
    return known.people.map((one) => [one.person_id, one.name]);
}
export function assets(...kinds) {
    return known.assets
        .filter((one) => kinds.includes(one.kind))
        .map((one) => [one.asset_id, one.name]);
}
