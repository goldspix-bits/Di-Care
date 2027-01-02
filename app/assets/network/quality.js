import { everyone, partly } from "./figures.js";
import { figure, lastFull, library, shown, } from "./library.js";
import { behind, CAUSES, countedCard, inAreas, listed, missingCard, mountPage, namesOf, pickOne, pickPeriod, trendCard, typedCard, untyped, } from "./page.js";
import { drawRows } from "./panels.js";
const of = (code) => library(null).find((one) => one.code === code);
/** Such as "Fern is furthest behind with 84.7%." Empty if nobody is. */
export function whoIsBehind(both, kpi, n) {
    const values = both.places.map((one) => figure(kpi, [one.weeks[n]]));
    const at = behind(kpi, values);
    return at.length
        ? ` ${namesOf(both, at)} ${at.length === 1 ? "is" : "are"} furthest behind with ${shown(kpi, values[at[0]])}.`
        : "";
}
const lastWeek = (both) => {
    const n = lastFull(both, "weeks");
    return {
        n,
        care: both.care.total.weeks.find((_, m) => both.care.weeks[m]?.start === both.network.weeks[n]?.start),
    };
};
const NOTHING = "No centre has a booking in the last full week.";
export function journeyInShort(both) {
    const { n, care } = lastWeek(both);
    if (!care?.centres)
        return [NOTHING];
    const first = care.causes.find((one) => one.state === "missed");
    const lines = [
        `${care.delivered.toLocaleString()} of ${care.booked.toLocaleString()} booked sessions took place in the last full week.${whoIsBehind(both, of("came"), n)}`,
    ];
    if (care.missed)
        lines.push(`${care.patients_missed} of ${care.patients} patients missed at least one session.${first ? ` The most frequent reason: ${CAUSES[first.cause].toLowerCase()}, ${first.count} times.` : ""}`);
    if (care.lost)
        lines.push(`Of ${care.lost} lost sessions, ${care.followed} have somebody to follow up, and ${care.closed_in_time} were settled in time.`);
    return lines;
}
export function clinicalInShort(both) {
    const { n, care } = lastWeek(both);
    if (!care?.centres)
        return [NOTHING];
    const all = both.places.map((one) => one.weeks[n]);
    const four = figure(of("four_hours"), all);
    const lines = [
        `${care.timed ? `${shown(of("four_hours"), four)} of sessions lasted at least four hours in the last full week. ` : ""}${care.shortened} ended early.${whoIsBehind(both, of("shortened"), n)}`,
        care.shifts_counted
            ? `${care.shifts_short} of ${care.shifts_counted} counted shifts were short of staff.${whoIsBehind(both, of("shifts_short"), n)}`
            : "No centre counted its staff before a shift.",
        `Every water check was read on ${care.water_days} of ${care.care_days} days of care.${care.water_over ? ` ${care.water_over} readings were over the limit.` : ""}`,
    ];
    const without = untyped(both);
    if (without.length)
        lines.push(`${listed(without)} ${without.length === 1 ? "has" : "have"} not typed the totals of last month.`);
    return lines;
}
const sum = (list, part) => list.reduce((total, one) => total + part(one), 0);
/** The two choices that the first two cards share, and the numbers behind them. */
function chosen(page, both) {
    const { field, now } = pickPeriod(page, both, "when");
    const [where, place] = pickOne(page, "Centre", "where", [
        ["", everyone(page.missing)],
        ...both.places.map((one) => [one.id, one.name]),
    ]);
    if (place)
        page.missing = 0;
    const list = now
        ? both.places
            .filter((one) => !place || one.id === place)
            .flatMap((one) => one[now.which][now.n] ?? [])
        : [];
    return { fields: [field, where], list };
}
const stepsCard = {
    name: "steps",
    draw: (card, both, page) => {
        const { el } = page.work;
        card.appendChild(el("h2", undefined, "From the booking to the next step"));
        const { fields, list } = chosen(page, both);
        const row = el("div", "dc-work-row");
        for (const field of fields)
            row.appendChild(field);
        card.appendChild(row);
        const count = (part) => sum(list, (one) => part(one.care));
        const rows = (steps) => {
            const all = steps[0][2];
            drawRows(page.work, card, steps.map(([code, label, value]) => ({
                code,
                label,
                value,
                text: all
                    ? `${value.toLocaleString()} · ${Math.round((100 * value) / all)}%`
                    : "0",
            })), all);
        };
        card.appendChild(el("h3", undefined, "Sessions"));
        rows([
            ["booked", "Booked", count((c) => c.booked)],
            ["delivered", "Patient came and got care", count((c) => c.delivered)],
            ["completed", "Not ended early", count((c) => c.delivered - c.shortened)],
        ]);
        card.appendChild(el("h3", undefined, "Sessions that were missed, shortened or cancelled"));
        rows([
            ["lost", "Lost", count((c) => c.lost)],
            ["followed", "Somebody follows up", count((c) => c.followed)],
            ["closed", "Settled", count((c) => c.closed)],
            ["closed_in_time", "Settled in time", count((c) => c.closed_in_time)],
        ]);
    },
};
const causesCard = (states, own) => ({
    name: "causes",
    draw: (card, both, page) => {
        const { el } = page.work;
        card.appendChild(el("h2", undefined, "Reasons that the nurses gave"));
        const { fields, list } = chosen(page, both);
        // On the page of the journey, the card above has these two fields.
        if (own) {
            const row = el("div", "dc-work-row");
            for (const field of fields)
                row.appendChild(field);
            card.appendChild(row);
        }
        for (const [state, heading] of states) {
            const counts = new Map();
            for (const one of list)
                for (const { state: of, cause, count } of one.care.causes)
                    if (of === state)
                        counts.set(cause, (counts.get(cause) ?? 0) + count);
            const sorted = [...counts].sort((a, b) => b[1] - a[1]);
            card.appendChild(el("h3", undefined, heading));
            if (sorted.length)
                drawRows(page.work, card, sorted.map(([cause, value]) => ({
                    code: `${state}/${cause}`,
                    label: CAUSES[cause],
                    value,
                    text: value.toLocaleString(),
                })), sorted[0][1]);
            else
                card.appendChild(el("p", undefined, partly(page.missing, "None in this period.")));
        }
        card.appendChild(el("p", "dc-work-small", "The words of the nurse stay at the centre. Here they are only sorted into these groups."));
    },
});
const JOURNEY = ["journey"];
export function mountJourney(root, operations) {
    const [counted, typed] = [
        inAreas(JOURNEY, "counted"),
        inAreas(JOURNEY, "typed"),
    ];
    return mountPage(root, operations, "Patients and journey", journeyInShort, [
        stepsCard,
        causesCard([["missed", "Why patients missed a session"]], false),
        countedCard(counted),
        trendCard([...counted, ...typed]),
        typedCard(typed),
        missingCard(JOURNEY),
    ]);
}
const CLINICAL = ["clinical", "people", "safety"];
export function mountClinical(root, operations) {
    const [counted, typed] = [
        inAreas(CLINICAL, "counted"),
        inAreas(CLINICAL, "typed"),
    ];
    return mountPage(root, operations, "Clinical and workforce", clinicalInShort, [
        countedCard(counted),
        typedCard(typed),
        causesCard([["shortened", "Why sessions ended early"]], true),
        trendCard([...counted, ...typed]),
        missingCard(CLINICAL),
    ]);
}
