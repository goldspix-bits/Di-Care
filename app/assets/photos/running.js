const two = (n) => String(n).padStart(2, "0");
const day = (at) => `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
/** The treatments that run now. One that began yesterday can still run after midnight. */
export async function runningSessions(read, now = new Date()) {
    const before = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    const found = [];
    for (const service_date of [day(now), day(before)]) {
        let cursor = null;
        do {
            const page = await read({ service_date, cursor });
            found.push(...page.sessions.filter(({ state }) => state === "started"));
            cursor = page.next_cursor;
        } while (cursor);
    }
    return found;
}
