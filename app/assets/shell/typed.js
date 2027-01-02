/** Both parts of a decimal number, without the zeros that say nothing. */
const parts = (value) => {
    const found = /^0*(\d*)(?:\.(\d*?)0*)?$/.exec(value.trim());
    return found && [found[1] ?? "", found[2] ?? ""];
};
/** Exactly, as the server compares them. Rounding could make two values equal. */
export function above(value, limit) {
    const [one, other] = [parts(value), parts(limit)];
    if (!one || !other)
        return Number(value) > Number(limit);
    if (one[0].length !== other[0].length)
        return one[0].length > other[0].length;
    return one[0] === other[0] ? one[1] > other[1] : one[0] > other[0];
}
/** One spelling for each number. What is no number stays as it is. */
export const plainNumber = (value) => parts(value)?.join(".") ?? value;
/** The same number, in whatever spelling. */
export const sameNumber = (one, other) => plainNumber(one) === plainNumber(other);
/**
 * When each value of a reading was first typed, and the last stops that were known then.
 * Spelling it in another way, or saving it later, does not make it a newer reading. An
 * empty field begins a new one, and so does another meter.
 */
export function createTyped(now, holds) {
    const first = new Map();
    let owner = "";
    const key = (value) => parts(value)?.join(".") ?? value.trim();
    const entry = () => {
        const known_holds = [...new Set(holds())];
        return {
            captured_at: new Date(now()).toISOString(),
            ...(known_holds.length && { known_holds }),
        };
    };
    return {
        note(value, meter = "") {
            owner = value.trim() ? meter || owner : "";
            if (!value.trim())
                first.clear();
            else if (!first.has(key(value)))
                first.set(key(value), entry());
        },
        /**
         * Whether the value was entered for another meter, so that it has to go. A value
         * that came before any meter belongs to the first one that is chosen. No meter, or
         * one whose number is not complete, decides nothing yet.
         */
        moved(meter) {
            if (!meter)
                return false;
            if (!owner && first.size)
                owner = meter;
            if (!owner || owner === meter)
                return false;
            first.clear();
            owner = "";
            return true;
        },
        of(value, meter = "") {
            owner = meter || owner;
            return first.get(key(value)) ?? [...first.values()][0] ?? entry();
        },
    };
}
