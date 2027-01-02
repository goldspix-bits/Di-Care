import { minor, money } from "../rates/money.js";
import { createWork } from "../shell/work.js";
const DAY = "2026-12-01";
const PROBLEMS = {
    before_the_sale: "is before the sale",
    after_expiry: "is after the package expired",
    no_session_left: "has no session left",
    more_than_unused: "is more than what is unused",
};
/** Exercises with made-up money. The answers are shown and never kept. */
export function mountRehearsal(root, operations) {
    let shared = null;
    let packed = null;
    const draft = {
        billed: "3000",
        collected: "2700",
        percent: "20",
        explained: "0",
        sessions: "10",
        price: "20000",
        paid: "10000",
        used: "2",
        refund: "0",
        expires: "2026-12-31",
        as_of: "2026-12-15",
    };
    const work = createWork(root, {
        render,
        look: async () => { },
        me: operations.me,
        refusals: {
            invalid_request: "One of these values cannot be used.",
            expires_before_the_sale: "The last day is before the sale.",
        },
    });
    const { el, mark, button, input, part } = work;
    work.add("share", "dc-work-card");
    work.add("pack", "dc-work-card");
    const amount = (name) => minor(draft[name]);
    const count = (name) => /^\d{1,3}$/.test(draft[name].trim()) ? Number(draft[name]) : null;
    function share() {
        const [billed, collected, explained] = [
            amount("billed"),
            amount("collected"),
            amount("explained"),
        ];
        const percent = /^\d{1,3}(\.\d{1,2})?$/.test(draft.percent.trim())
            ? Math.round(Number(draft.percent) * 100)
            : null;
        if (billed === null ||
            collected === null ||
            explained === null ||
            percent === null ||
            percent > 10000)
            return work.invalid("share", "Enter amounts like 3000 or 3000.50, and a percentage up to 100.");
        const body = {
            basis: "billed",
            rates: [{ share_bp: percent, valid_from: DAY }],
            charges: [{ ref: "BILL-1", service_date: DAY, amount_minor: billed }],
            collections: [
                { ref: "PAY-1", charge_ref: "BILL-1", amount_minor: collected },
            ],
            differences: explained
                ? [
                    {
                        ref: "DIFF-1",
                        charge_ref: "BILL-1",
                        kind: "deduction",
                        amount_minor: explained,
                    },
                ]
                : [],
        };
        void work.submit("share", async () => {
            shared = await operations.share(body);
            return "Worked out. Nothing was kept or paid.";
        });
    }
    function pack() {
        const [price, paid, refund] = [
            amount("price"),
            amount("paid"),
            amount("refund"),
        ];
        const [sessions, used] = [count("sessions"), count("used")];
        if (!price ||
            paid === null ||
            refund === null ||
            !sessions ||
            used === null ||
            !draft.expires ||
            !draft.as_of)
            return work.invalid("pack", "Enter whole sessions, amounts and dates.");
        const moves = [];
        if (paid)
            moves.push({
                ref: "PAY-1",
                kind: "payment",
                on: DAY,
                amount_minor: paid,
            });
        for (let n = 1; n <= used; n++)
            moves.push({ ref: `SESSION-${n}`, kind: "session", on: DAY });
        if (refund)
            moves.push({
                ref: "REFUND-1",
                kind: "refund",
                on: draft.as_of,
                amount_minor: refund,
            });
        const body = {
            sessions,
            price_minor: price,
            sold_on: DAY,
            expires_on: draft.expires,
            as_of: draft.as_of,
            moves,
        };
        void work.submit("pack", async () => {
            packed = await operations.pack(body);
            return "Worked out. Nothing was kept or paid.";
        });
    }
    function fields(card, disabled, list) {
        for (const [label, name] of list)
            card.appendChild(input(label, name, draft[name], (value) => (draft[name] = value), {
                type: name === "expires" || name === "as_of" ? "date" : "text",
                disabled,
            }));
    }
    function answers(card, name, list) {
        for (const [key, text] of list) {
            const node = el("p", "dc-work-item", text);
            mark(node, `${name}-${key}`);
            card.appendChild(node);
        }
    }
    function render() {
        if (work.closed())
            return;
        const sharing = work.busy("share");
        part("share", [shared, sharing], (card) => {
            card.appendChild(el("h2", undefined, "Exercise: the share of a hospital"));
            card.appendChild(el("p", "dc-work-note", "Made-up money. Do not enter a real bill."));
            work.result(card, "share");
            fields(card, sharing, [
                ["Billed, in rupees", "billed"],
                ["Collected, in rupees", "collected"],
                ["Explained as a deduction, in rupees", "explained"],
                ["Share of the hospital, in percent", "percent"],
            ]);
            card.appendChild(button("Work it out", "share", "true", share, sharing));
            if (!shared)
                return;
            const problem = shared.lines[0]?.problem;
            answers(card, "share", [
                // The line was left out of the sums, so they would say zero.
                ...(problem
                    ? []
                    : [
                        [
                            "billed",
                            `If the contract counts what was billed: ${money(shared.billed_share_minor)}`,
                        ],
                        [
                            "collected",
                            `If it counts what was collected: ${money(shared.collected_share_minor)}`,
                        ],
                    ]),
                [
                    "unresolved",
                    problem === "more_than_billed"
                        ? "More came in than was billed. Check this first."
                        : shared.unresolved_minor
                            ? `Not explained yet: ${money(shared.unresolved_minor)}`
                            : "Everything is explained.",
                ],
            ]);
        });
        const packing = work.busy("pack");
        part("pack", [packed, packing], (card) => {
            card.appendChild(el("h2", undefined, "Exercise: a prepaid package"));
            card.appendChild(el("p", "dc-work-note", `Made-up money. The package is sold on ${DAY}.`));
            work.result(card, "pack");
            fields(card, packing, [
                ["Sessions in the package", "sessions"],
                ["Price, in rupees", "price"],
                ["Paid so far, in rupees", "paid"],
                ["Sessions used", "used"],
                ["Refund asked for, in rupees", "refund"],
                ["Last day of the package", "expires"],
                ["Look at it on", "as_of"],
            ]);
            card.appendChild(button("Work it out", "pack", "true", pack, packing));
            if (!packed)
                return;
            answers(card, "pack", [
                [
                    "left",
                    `${packed.used} used, ${packed.left} left, ${packed.expired} expired`,
                ],
                ["deposit", `Paid and not used: ${money(packed.deposit_minor)}`],
                ["owed", `Used and not paid: ${money(packed.owed_minor)}`],
                ...packed.problems.map((p) => [
                    "problem",
                    `${p.ref} was not counted: it ${PROBLEMS[p.problem] ?? p.problem}.`,
                ]),
            ]);
        });
    }
    render();
    return work.close;
}
