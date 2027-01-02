import { createWork } from "../shell/work.js";
import { plainNumber } from "../shell/typed.js";
import { fromCode } from "../shell/words.js";
import { inTurn } from "./tablet.js";
const AGAIN = 15_000;
// Room that is given up for a reading when the storage is full.
const SPARE = "di-care-unsaved-spare";
// In pieces, so that two pages that take one at the same moment take no more than that.
const PIECES = Array.from({ length: 10 }, (_, n) => `${SPARE}/${n}`);
const PIECE = "-".repeat(2_000);
// Only a small entry may use it, so that every open form still finds room for a mark.
const SMALL = 1_000;
// Changes each time that one leaves this list, perhaps for the store of the tablet.
const MOVES = "di-care-unsaved-moves";
// Longer than a request may take. Until then, its own page takes care of it.
const UNDER_WAY = 15_000;
// The same for a repeat, which may take longer.
const TRYING = 25_000;
/** One measurement, whatever the spelling of its value. */
export const sameReading = (one, other) => one !== null && textOf(one) === textOf(other);
const textOf = ({ meter_id, unit, value, captured_at }) => JSON.stringify([meter_id, unit, plainNumber(value), captured_at]);
/**
 * A name for a measurement that does not show what was measured. It stays here after
 * somebody settled it. It is long enough that no two measurements share one, and it is
 * no secret: who knows the meter and the time could still try every value.
 */
const nameOf = (request) => [1, 2].map((seed) => mixed(textOf(request), seed).toString(36)).join("-");
/** Shows that an entry was changed or damaged, for example its author. It is no seal. */
const sumOf = ({ id, me, request, tablet, at, refused }) => mixed(JSON.stringify([id, me, request, !!tablet, at, refused]), 3);
/** 53 bits of a text, by the public function cyrb53. */
function mixed(text, seed) {
    let [one, two] = [0xdeadbeef ^ seed, 0x41c6ce57 ^ seed];
    for (let n = 0; n < text.length; n++) {
        const code = text.charCodeAt(n);
        one = Math.imul(one ^ code, 2654435761);
        two = Math.imul(two ^ code, 1597334677);
    }
    one = Math.imul(one ^ (one >>> 16), 2246822507);
    one ^= Math.imul(two ^ (two >>> 13), 3266489909);
    two = Math.imul(two ^ (two >>> 16), 2246822507);
    two ^= Math.imul(one ^ (one >>> 13), 3266489909);
    return 4294967296 * (2097151 & two) + (one >>> 0);
}
const whole = (request) => [
    request?.meter_id,
    request?.unit,
    request?.value,
    request?.captured_at,
].every((one) => typeof one === "string");
/** While one of these is open, no session starts and no loop is released here. */
export function createUnsaved(options) {
    const { me, changed } = options;
    const now = options.now ?? Date.now;
    const start = `di-care-unsaved/${options.name}/`;
    // What was sent without being written down, and the storage refused. Only this page
    // knows of it.
    const memory = new Map();
    // Every reading has a place of its own, so nothing that happens to one can touch
    // another that has the same number. An earlier version had one place for each number.
    const placeOf = ({ id, request }) => request ? `${id}|${nameOf(request)}` : id;
    // Each try of each page counts for itself, by hand or by itself.
    const page = `${Math.random()}`.slice(2, 10);
    let next = 0;
    let sending = null;
    function read(id, text, summed = false) {
        try {
            const { me: author, request, refused, tablet, at, sum, } = JSON.parse(text ?? "");
            if (typeof author === "string" && whole(request)) {
                const one = {
                    id,
                    me: author,
                    request,
                    ...(tablet && { tablet }),
                    ...(typeof at === "number" && { at }),
                    ...(refused && { refused }),
                };
                if (sum === sumOf(one))
                    return one;
                // An earlier version wrote no sum, so nobody knows whether it was changed.
                if (sum === undefined && !summed)
                    return { ...one, refused: one.refused ?? "unverified" };
            }
        }
        catch {
            // It still stands for a reading.
        }
        return { id, me: "", request: null };
    }
    function list() {
        const found = new Map(memory);
        try {
            const place = options.storage();
            for (let n = 0; n < place.length; n++) {
                const key = place.key(n);
                if (!key?.startsWith(start))
                    continue;
                const own = key.slice(start.length);
                const [id = own, name] = own.split("|");
                const one = read(id, place.getItem(key), name !== undefined);
                // What nobody can read, or somebody changed, is only known by its place.
                if (!one.request || (name !== undefined && placeOf(one) !== own))
                    Object.assign(one, { id: own, me: "", request: null });
                found.set(placeOf(one), one);
            }
        }
        catch {
            // This browser keeps nothing, and then no reading goes out.
        }
        return [...found.values()];
    }
    /** What no page is just sending. The clock of this tablet can be set back. */
    const overdue = () => list().filter(({ at }) => at === undefined || now() < at || now() - at > UNDER_WAY);
    /** Whether it is written down, so that every page knows, also after this one. */
    function write(one) {
        const { id: _, ...rest } = one;
        const text = JSON.stringify({ ...rest, sum: sumOf(one) });
        if (!keep(start + placeOf(one), text))
            return false;
        memory.delete(placeOf(one));
        return true;
    }
    function keep(key, text) {
        try {
            const place = options.storage();
            try {
                place.setItem(key, text);
            }
            catch {
                if (text.length > SMALL)
                    return false;
                return PIECES.some((piece) => {
                    if (place.getItem(piece) === null)
                        return false;
                    place.removeItem(piece);
                    try {
                        place.setItem(key, text);
                        return true;
                    }
                    catch {
                        // Another page was faster.
                        return false;
                    }
                });
            }
            return true;
        }
        catch {
            return false;
        }
    }
    const note = () => `${Math.random()}`.padEnd(24, "0");
    /** Without room for one more reading, nothing starts here. */
    function prepared() {
        const kept = [...memory.values()].every(write);
        try {
            const place = options.storage();
            // A note that is there can always be changed for one of the same length.
            if (place.getItem(MOVES) === null)
                place.setItem(MOVES, note());
            // An earlier version kept it in one piece.
            place.removeItem(SPARE);
            let left = 0;
            for (const piece of PIECES)
                try {
                    if (place.getItem(piece) === null)
                        place.setItem(piece, PIECE);
                    left++;
                }
                catch {
                    // It is full.
                }
            // Enough for the forms that are open now. No other one opens below that.
            return kept && left >= PIECES.length / 2;
        }
        catch {
            return false;
        }
    }
    /** Whether it is still there. Another reading can have its number by now. */
    const held = (one) => list().some(({ id, request }) => id === one.id &&
        (one.request ? sameReading(request, one.request) : request === null));
    function drop(which) {
        const there = which.filter(held);
        if (!there.length)
            return;
        try {
            options.storage().setItem(MOVES, note());
        }
        catch {
            // Then nothing could be written down here either.
        }
        for (const one of there) {
            const own = placeOf(one);
            memory.delete(own);
            try {
                const place = options.storage();
                place.removeItem(start + own);
                const old = start + one.id;
                const text = place.getItem(old);
                if (text !== null && placeOf(read(one.id, text)) === own)
                    place.removeItem(old);
                // Another page can still be trying, so its mark stays until it is over.
                for (const by of ["hand", "auto"])
                    place.removeItem(`${tries}${own}/${by}${page}`);
            }
            catch {
                // Then it was never there.
            }
        }
        changed();
    }
    async function sendMine() {
        for (const one of overdue()) {
            const { request } = one;
            if (one.me !== me || one.refused || !request)
                continue;
            // Somebody can have settled it while another one was sent.
            if (!held(one))
                continue;
            if (gone(request)) {
                drop([one]);
                continue;
            }
            try {
                if (!renew(request, "auto"))
                    continue;
                await options.send({ ...one, request });
                drop([one]);
            }
            catch (error) {
                const { status, detail } = (error ?? {});
                const code = typeof detail?.code === "string" ? detail.code : "unknown";
                failed(request, one.tablet, "auto");
                // Nobody judged it.
                if (![404, 409, 422].includes(status))
                    continue;
                if (code === "session_changed")
                    return;
                // Another page can have settled it meanwhile.
                await turn(() => held(one) && write({ ...one, refused: code }));
                changed();
            }
        }
    }
    function put(id, request, tablet = false) {
        const there = list().find((one) => sameReading(one.request, request));
        if (there && there.at === undefined)
            return;
        const one = {
            id: there?.id ?? id,
            me,
            request,
            ...(tablet && { tablet }),
        };
        if (!write(one))
            memory.set(placeOf(one), one);
        changed();
    }
    // Each try has its own entry, so that no page writes over the mark of another.
    const tries = `di-care-unsaved-try/${options.name}/`;
    /** Whether it may still arrive. A try that takes longer than it may is over. */
    function trying(own) {
        let found = false;
        try {
            const place = options.storage();
            const keys = Array.from({ length: place.length }, (_, n) => place.key(n));
            for (const key of keys) {
                if (!key?.startsWith(tries))
                    continue;
                const since = now() - Number(place.getItem(key));
                // Somebody set the clock back, so nobody knows for how long it goes on.
                if (since < 0)
                    place.setItem(key, `${now()}`);
                if (since > TRYING)
                    place.removeItem(key);
                else if (key.startsWith(`${tries}${own}/`))
                    found = true;
            }
        }
        catch {
            // Then nothing goes out either.
        }
        return found;
    }
    const done = `di-care-unsaved-done/${options.name}/`;
    /**
     * Whether somebody settled it. A form that is still open may not send it again, and it
     * can stay open for as long as it likes.
     */
    function gone(request) {
        try {
            return options.storage().getItem(done + nameOf(request)) !== null;
        }
        catch {
            // Without the storage, nothing goes out.
            return false;
        }
    }
    // A repeat and a person who settles the same reading take turns, in all pages.
    const turn = (work) => inTurn(`di-care-unsaved/${options.name}`, async () => work());
    const same = (request) => list().find((one) => sameReading(one.request, request));
    /** Before it goes out again or into the store. False if it may not. */
    function renew(request, by = "hand") {
        const there = same(request);
        if (!there)
            return false;
        if (!keep(`${tries}${placeOf(there)}/${by}${page}`, `${now()}`))
            return false;
        // Somebody can have settled it before the mark was there.
        return !!same(request);
    }
    /**
     * It went out and got no answer. Somebody can have settled it meanwhile, and then it
     * stays settled.
     */
    function failed(request, tablet = false, by = "hand") {
        const there = same(request);
        if (!there)
            return;
        const { at, ...rest } = there;
        if (at !== undefined || (tablet && !there.tablet)) {
            const one = { ...rest, ...(tablet && { tablet }) };
            if (!write(one))
                memory.set(placeOf(one), one);
            // Somebody can have settled it between the look and this.
            if (gone(request))
                drop([one]);
        }
        try {
            options.storage().removeItem(`${tries}${placeOf(there)}/${by}${page}`);
        }
        catch {
            // It is over after a while.
        }
        changed();
    }
    return {
        list,
        renew,
        failed,
        /** What a manager decides. False while it may still arrive: then it has to wait. */
        settle: (id, shown) => turn(() => {
            const there = list().find((one) => one.id === id && (!shown || sameReading(one.request, shown)));
            // What was shown is gone, and nobody has looked at another one.
            if (!there)
                return true;
            const own = placeOf(there);
            if (trying(own))
                return false;
            // The place of one that got damaged still has the name of its measurement.
            const name = there.request ? nameOf(there.request) : own.split("|")[1];
            const mark = name && done + name;
            if (mark && !keep(mark, "1"))
                return false;
            drop([there]);
            // One can have begun at this very moment.
            if (trying(own)) {
                if (!write(there))
                    memory.set(own, there);
                if (mark)
                    options.storage().removeItem(mark);
                changed();
                return false;
            }
            return true;
        }),
        overdue,
        /** Whether closing this page would lose one. It tries once more to write it down. */
        onlyHere: () => {
            prepared();
            return memory.size > 0;
        },
        /** Then even the mark of a reading could get lost, so nobody may enter one. */
        noRoom: () => !prepared(),
        /** Compare it before and after a look into the store. */
        moves() {
            try {
                return options.storage().getItem(MOVES);
            }
            catch {
                return null;
            }
        },
        /** Whether one is open, or the next one could get lost. */
        waits: () => !prepared() || list().length > 0,
        /**
         * Before a reading goes out. Without this, nobody would know of it if this page is
         * closed. Anything but "yes" says why it may not go out.
         */
        begin: (id, request, tablet = false) => turn(() => {
            const all = list();
            const there = all.find((one) => sameReading(one.request, request));
            // There can be room by now, or it has a number of its own.
            const again = there?.refused === "no_room" || there?.refused === "command_conflict";
            if (!there && gone(request))
                return "settled_meanwhile";
            const other = `${id}~`;
            if (there?.id.startsWith(other) ||
                all.some((one) => one.id === id && one !== there)) {
                // Something else has this number. What stands for this one has another, so
                // that it still counts when the first one is settled.
                if (!there) {
                    const { known_holds: _, ...short } = request;
                    const refused = "command_conflict";
                    const left = { id: other + page, me, request: short, refused };
                    if (all.some((one) => one.id === left.id))
                        left.id += `~${note()}`;
                    if (!write(left))
                        memory.set(placeOf(left), left);
                    changed();
                }
                return "command_conflict";
            }
            if (there && !again)
                return renew(request) ? "yes" : "no_room";
            const one = { id, me, request, at: now(), ...(tablet && { tablet }) };
            const mark = `${tries}${placeOf(one)}/hand${page}`;
            const kept = keep(mark, `${now()}`) && write(one);
            if (!kept) {
                // It does not go out. What stands for it needs hardly any room.
                const { known_holds: _, ...short } = request;
                const left = { id, me, request: short, refused: "no_room" };
                // One from an earlier try stays, because it is written down.
                if (!there && !write(left))
                    memory.set(placeOf(left), left);
                try {
                    options.storage().removeItem(mark);
                }
                catch {
                    // It was never there.
                }
            }
            else if (there && there.id !== id)
                drop([there]);
            changed();
            return kept ? "yes" : "no_room";
        }),
        /** It has no answer, so it is sent again. */
        put,
        /** The server or the store of this tablet has it now, perhaps under another key. */
        settled(request) {
            drop(list().filter((one) => sameReading(one.request, request)));
        },
        /** The server refused this one. Another reading under the same number stays. */
        forget(id, request) {
            drop(request ? [{ id, request }] : list().filter((one) => one.id === id));
        },
        /** Sends again what the signed-in person entered. */
        send(hurry = false) {
            if (!hurry && now() < next)
                return Promise.resolve();
            next = now() + AGAIN;
            // What a page that was closed left behind.
            trying("");
            sending ??= sendMine().finally(() => (sending = null));
            return sending;
        },
    };
}
export const NO_ROOM = "This browser has no room to keep a reading, so no water reading can be entered here. Use another tablet or paper. If the value is above the limit, follow the procedure for unsafe water now.";
/** The browser asks the person before it closes a page that alone knows of a reading. */
export function warnBeforeClosing(page, unsaved, signal) {
    page.addEventListener("beforeunload", (event) => {
        if (unsaved.onlyHere())
            event.preventDefault();
    }, { signal });
}
/** Names each one, so that nobody settles another by mistake. */
export function mountUnsaved(root, options) {
    const { unsaved, me } = options;
    const work = createWork(root, {
        render,
        look: async () => { },
        refusals: {},
        me,
    });
    const { el, mark, button } = work;
    work.add("unsaved");
    let wait = "";
    function render() {
        if (work.closed())
            return;
        const found = unsaved.overdue();
        const blind = !unsaved.list().length && unsaved.waits();
        root.hidden = !found.length && !blind;
        work.part("unsaved", [found, blind, wait], (card) => {
            card.className = root.hidden ? "" : "dc-work-card";
            if (blind) {
                const text = "This browser has no room to keep a water reading. No session starts, no loop is released and no reading is sent here. Free some storage or use another tablet.";
                const alert = el("p", "dc-work-note dc-work-bad", text);
                alert.setAttribute("role", "alert");
                mark(alert, "unsaved-blind");
                card.appendChild(alert);
            }
            if (!found.length)
                return;
            const note = el("p", "dc-work-note dc-work-bad", "Nobody knows whether the server has the water readings below. No session starts and no loop is released in this browser until each one is settled. They are sent again when whoever entered them is signed in here and the server answers. If a value was above the limit, follow the procedure for unsafe water now. A reading that you go on without can still arrive. Then it counts, and a value above the limit puts the loop on hold.");
            note.setAttribute("role", "alert");
            mark(note, "unsaved-note");
            card.appendChild(note);
            const rows = el("ul", "dc-work-list");
            for (const one of found) {
                const { request } = one;
                const seen = options.canSee || one.me === me;
                const what = !seen
                    ? "A water reading that somebody else entered."
                    : request
                        ? `Meter ${request.meter_id}: ${request.value} ${request.unit}, read ${new Date(request.captured_at).toLocaleString()}.`
                        : "A reading that cannot be shown. Read every meter again.";
                const why = one.refused && seen
                    ? one.refused === "no_room"
                        ? " It was not sent, because this browser had no room for it. Read the meter again."
                        : one.refused === "unverified"
                            ? " An earlier version of this page kept it, and nothing shows whether it was changed since. It is not sent. Read the meter again."
                            : one.refused === "command_conflict"
                                ? " It was not taken, because its number belongs to another entry. Read the meter again."
                                : ` The server did not take it: ${fromCode(one.refused).toLowerCase()}. Read the meter again.`
                    : "";
                const row = el("li", "dc-work-item", what + why);
                mark(row, "unsaved", one.id);
                // Its author has seen why it was refused. Anything else needs a manager.
                if ((options.canSettle && seen) || (one.refused && one.me === me))
                    row.appendChild(button("This meter was read again and entered. Go on without this one", "settle-unsaved", one.id, () => void unsaved.settle(one.id, request).then((done) => {
                        wait = done ? "" : one.id;
                        render();
                    })));
                if (wait === one.id)
                    row.appendChild(el("p", "dc-work-note dc-work-bad", "It is just being sent once more, so it may still arrive. Try again in half a minute."));
                rows.appendChild(row);
            }
            card.appendChild(rows);
        });
    }
    render();
    return { render, close: work.close };
}
