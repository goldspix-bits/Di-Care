import { named } from "../shell/names.js";
import { refusal } from "../shell/words.js";
import { createWork } from "../shell/work.js";
// In the order of the form. Fields of one line belong together.
const FORM = [
    [
        "Patients",
        [
            [
                ["patients", "Patients on regular dialysis"],
                ["catheter_patients", "Of these, with a catheter"],
            ],
            [
                ["admissions", "Admissions to a hospital"],
                ["deaths", "Deaths"],
            ],
        ],
    ],
    [
        "Results of treatment",
        [
            [
                ["adequacy_tested", "Patients with a Kt/V result"],
                ["adequacy_met", "Of these, above 1.4"],
            ],
            [
                ["haemoglobin_tested", "Patients with a haemoglobin result"],
                ["haemoglobin_met", "Of these, from 10 to 12 g/dL"],
            ],
            [["complications", "Sessions with a serious complication"]],
        ],
    ],
    [
        "Infections and water",
        [
            [
                ["catheter_days", "Catheter days, all patients added up"],
                ["infections", "Bloodstream infections from a catheter"],
            ],
            [
                ["lab_water_tests", "Laboratory tests of the water"],
                ["lab_water_passed", "Of these, passed"],
            ],
        ],
    ],
    [
        "Staff and complaints",
        [
            [
                ["staff", "Clinical staff"],
                ["staff_trained", "Of these, with training up to date"],
            ],
            [
                ["complaints", "Complaints received"],
                ["complaints_closed", "Of these, closed"],
            ],
        ],
    ],
];
const PAIRS = FORM.flatMap(([, lines]) => lines).filter((line) => line.length === 2 && line[0][0] !== "admissions");
const LABELS = new Map(FORM.flatMap(([, lines]) => lines.flat()));
const REFUSALS = {
    stale_revision: "Somebody else saved this month meanwhile. Their numbers are shown beside yours. Correct them, then save again.",
    not_a_full_month: "Only a month that is over can be typed.",
};
/** Reads the typed text. The answer is the totals, or what is wrong with them. */
export function totalsOf(typed) {
    const totals = {};
    for (const [field, label] of LABELS) {
        const text = (typed.get(field) ?? "").trim();
        if (!text)
            continue;
        if (!/^\d{1,6}$/.test(text))
            return `“${label}” needs a whole number.`;
        totals[field] = Number(text);
    }
    for (const [[whole, first], [part, second]] of PAIRS) {
        const [all, some] = [totals[whole], totals[part]];
        if (whole === "patients" && some === undefined)
            continue;
        if ((all === undefined) !== (some === undefined))
            return `Fill in both “${first}” and “${second}”, or neither.`;
        if (part !== "infections" && (some ?? 0) > (all ?? 0))
            return `“${second}” can't be more than “${first}”.`;
    }
    return Object.keys(totals).length ? totals : "Fill in at least one number.";
}
/** For the manager of a centre: a short form once a month, without any patient. */
export function mountMonthly(root, operations) {
    let found = null;
    let trouble = null;
    let latest = 0;
    let month = "";
    // What the form was filled from, and what is in it now.
    let filled = "";
    let base = 0;
    let typed = new Map();
    const work = createWork(root, {
        render,
        look,
        refusals: REFUSALS,
        me: "",
        ...(operations.createIdempotencyKey
            ? { createIdempotencyKey: operations.createIdempotencyKey }
            : {}),
    });
    const { el, part } = work;
    work.add("form", "dc-work-card");
    async function look() {
        const mine = ++latest;
        try {
            const answer = await operations.read();
            if (work.closed() || mine !== latest)
                return;
            found = answer;
            trouble = null;
            // The newest month first. An older one can be chosen.
            month ||= answer.months[0] ?? "";
            fill();
        }
        catch (error) {
            if (work.closed() || mine !== latest)
                return;
            trouble = refusal(error) ?? "No answer. This page may be out of date.";
        }
        render();
    }
    const recordOf = (which) => found?.records.find((one) => one.month === which);
    /** Numbers that somebody typed here stay until this month was saved. */
    function fill() {
        const record = recordOf(month);
        base = record?.revision ?? 0;
        const now = `${month}/${base}`;
        if (filled === now)
            return;
        const kept = filled.startsWith(`${month}/`) && !work.busy("form") && dirty;
        filled = now;
        if (kept)
            return;
        typed = new Map();
        for (const field of LABELS.keys()) {
            const value = record?.totals[field];
            if (value != null)
                typed.set(field, String(value));
        }
    }
    let dirty = false;
    const nameOf = (date) => new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
        month: "long",
        year: "numeric",
        timeZone: "UTC",
    });
    function save() {
        const totals = totalsOf(typed);
        if (typeof totals === "string")
            return work.invalid("form", totals);
        const [on, previous_revision] = [month, base];
        const body = {
            recorded_at: new Date().toISOString(),
            previous_revision,
            totals,
        };
        void work.submit("form", async (key) => {
            await operations.record({ month: on, key, body });
            dirty = false;
            return `Saved for ${nameOf(on)}. The head office can see it now.`;
        });
    }
    function render() {
        part("form", [found, trouble, month, filled], (card) => {
            card.appendChild(el("h2", undefined, "Totals of the month"));
            if (trouble) {
                const node = el("p", "dc-work-note dc-work-bad", trouble);
                node.setAttribute("role", "alert");
                card.appendChild(node);
            }
            if (!found) {
                if (!trouble)
                    card.appendChild(el("p", undefined, "Loading."));
                return;
            }
            card.appendChild(el("p", undefined, "Type the numbers of the whole centre. Never write a name. Leave a field empty if nobody counted it, because empty is not zero."));
            if (found.definitions !== "approved")
                card.appendChild(el("p", "dc-work-note", "A clinician still has to approve what each number means. Until then, use this form only to practise."));
            card.appendChild(work.choice("Month", "month", month, found.months.map((one) => [
                one,
                `${nameOf(one)}${recordOf(one) ? "" : ", nothing typed yet"}`,
            ]), (value) => {
                month = value;
                dirty = false;
                work.forget("form");
                fill();
                render();
            }, work.busy("form")));
            const record = recordOf(month);
            if (record)
                card.appendChild(el("p", "dc-work-small", `Last saved ${new Date(record.recorded_at).toLocaleString()} by ${named(record.recorded_by)}, version ${record.revision}. Earlier versions are kept.`));
            for (const [heading, lines] of FORM) {
                card.appendChild(el("h3", undefined, heading));
                for (const line of lines) {
                    const row = el("div", "dc-work-row");
                    for (const [field, label] of line) {
                        // After somebody else saved, both numbers can be seen.
                        const saved = record?.totals[field];
                        const mine = typed.get(field) ?? "";
                        const other = dirty && record && String(saved ?? "") !== mine;
                        const node = work.input(other ? `${label} (saved: ${saved ?? "empty"})` : label, field, mine, (value) => {
                            dirty = true;
                            typed.set(field, value);
                        }, { disabled: work.busy("form") });
                        node.querySelector("input")?.setAttribute("inputmode", "numeric");
                        row.appendChild(node);
                    }
                    card.appendChild(row);
                }
            }
            work.result(card, "form");
            card.appendChild(work.button("Save this month", "save", month, save, work.busy("form")));
        });
    }
    render();
    void look();
    return work.close;
}
