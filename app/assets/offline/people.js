export const TRIES = 5;
export const LASTS = 72 * 3_600_000;
const ROUNDS = 600_000;
const keyOf = (context, account_id) => [
    context.operator_id,
    context.site_id,
    context.entity_id ?? "site",
    account_id,
].join("/");
async function digest(code, salt) {
    const { subtle } = globalThis.crypto;
    const key = await subtle.importKey("raw", new TextEncoder().encode(code), "PBKDF2", false, ["deriveBits"]);
    return subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: ROUNDS }, key, 256);
}
const equal = (one, other) => {
    const [a, b] = [new Uint8Array(one), new Uint8Array(other)];
    let differs = a.length ^ b.length;
    a.forEach((value, n) => (differs |= value ^ (b[n] ?? 0)));
    return differs === 0;
};
/**
 * People who set a code on this tablet while the server knew them. The code
 * keeps colleagues apart. It does not protect a tablet that somebody takes apart.
 */
export function createPeople(store, now = Date.now) {
    async function list() {
        const kept = [];
        for (const person of await store.all())
            if (person.until > now() && person.wrong < TRIES)
                kept.push(person);
            else
                await store.drop(person.id);
        return kept;
    }
    return {
        list,
        /** Call it only after the server has accepted the same code. */
        async remember(profile, code) {
            const salt = globalThis.crypto.getRandomValues(new Uint8Array(16));
            await store.put({
                ...profile,
                id: keyOf(profile.context, profile.account_id),
                salt,
                hash: await digest(code, salt),
                wrong: 0,
                until: now() + LASTS,
            });
        },
        /** The server knows best what somebody may do. It gives no more time. */
        async update(profile) {
            const id = keyOf(profile.context, profile.account_id);
            const found = (await list()).find((person) => person.id === id);
            if (found)
                await store.put({ ...found, ...profile, name: found.name });
        },
        /** Null for a wrong code. The fifth wrong one in a row removes the person. */
        async open(id, code) {
            const found = (await list()).find((person) => person.id === id);
            if (!found)
                return null;
            // Count first, so that closing the page does not give another try.
            const counted = { ...found, wrong: found.wrong + 1 };
            await store.put(counted);
            if (!equal(await digest(code, found.salt), found.hash)) {
                if (counted.wrong >= TRIES)
                    await store.drop(id);
                return null;
            }
            const right = { ...found, wrong: 0 };
            await store.put(right);
            return right;
        },
        forget: (context, account_id) => store.drop(keyOf(context, account_id)),
        /** For a tablet that was stopped. */
        async forgetPlace(context) {
            const place = keyOf(context, "");
            for (const person of await store.all())
                if (person.id.startsWith(place))
                    await store.drop(person.id);
        },
        close: store.close,
    };
}
const done = (transaction) => new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onabort = () => reject(transaction.error ?? new Error("Not stored"));
});
/** Null where the browser cannot keep anything safely. */
export async function openPeople() {
    if (!globalThis.isSecureContext || !globalThis.indexedDB)
        return null;
    const db = await new Promise((resolve, reject) => {
        const opening = indexedDB.open("di-care-people", 1);
        opening.onupgradeneeded = () => opening.result.createObjectStore("people", { keyPath: "id" });
        opening.onsuccess = () => resolve(opening.result);
        opening.onerror = () => reject(opening.error);
    });
    db.onversionchange = () => db.close();
    const write = async (act) => {
        const transaction = db.transaction("people", "readwrite", {
            durability: "strict",
        });
        const ended = done(transaction);
        act(transaction.objectStore("people"));
        await ended;
    };
    return createPeople({
        all: () => new Promise((resolve, reject) => {
            const request = db
                .transaction("people")
                .objectStore("people")
                .getAll();
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        }),
        put: (person) => write((store) => store.put(person)),
        drop: (id) => write((store) => store.delete(id)),
        close: () => db.close(),
    });
}
/** Opens the store for one piece of work. Without a store there is no answer. */
export async function withPeople(work) {
    const people = await openPeople().catch(() => null);
    if (!people)
        return null;
    try {
        return await work(people);
    }
    finally {
        people.close();
    }
}
