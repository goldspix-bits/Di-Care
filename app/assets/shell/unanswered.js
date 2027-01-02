/**
 * Commands whose answer never came, by screen and session. They stay known while the
 * page is open, so whoever returns to the screen can send exactly the same again.
 */
const kept = new Map();
/** One person at one centre. It is the same after the screen was locked. */
export function ownerOf(account, place) {
    const { operator_id, site_id, entity_id } = place;
    return JSON.stringify([account, operator_id, site_id, entity_id ?? null]);
}
/** Nobody but `owner` gets what they left open. */
export function unansweredOf(screen, owner) {
    if (!owner)
        return new Map();
    const key = JSON.stringify([screen, owner]);
    let found = kept.get(key);
    if (!found)
        kept.set(key, (found = new Map()));
    return found;
}
// These come from this tablet, before anything is sent.
const HERE = new Set([
    "readings_unsent",
    "use_after_end",
    "store_unread",
    "no_room",
]);
/**
 * Whether a repeated command was judged. The server lets a repeat wait for the first
 * try, so its refusal is final. A refused sign-in, or a check on this tablet, comes
 * before that and says nothing about the first try.
 */
export function judged(err) {
    const { status, detail } = (err ?? {});
    return (typeof status === "number" &&
        status >= 400 &&
        status < 500 &&
        ![401, 403, 408, 425, 429].includes(status) &&
        !HERE.has(detail?.code));
}
/**
 * The server checks the sign-in once more after it saved a command. So this answer
 * leaves open whether the command was carried out, also for a first try.
 */
export const sessionEnded = (err) => err?.status === 401;
