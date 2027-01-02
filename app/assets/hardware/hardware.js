import { tabletCode } from "../offline/strip.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";
const KINDS = {
    tablet: "Tablet",
    scanner: "Scanner",
    printer: "Printer",
};
const STATES = {
    spare: "spare",
    in_use: "in use",
    faulty: "faulty",
    on_way: "on its way here",
};
const TESTS = {
    tablet: [
        ["scanned", "It scanned a label"],
        ["synced", "It sent an entry to the server"],
    ],
    scanner: [["scanned", "It scanned a label"]],
    printer: [["printed", "It printed a readable label"]],
};
const PICK = ["", "Choose"];
const clock = (value) => new Date(value).toLocaleString();
/** Devices of this place, and what happens when one of them fails. */
export function mountHardware(root, operations) {
    const { can } = operations;
    let board = null;
    let trouble = null;
    let latest = 0;
    const fresh = { tag: "", kind: "", state: "in_use" };
    const fault = { tag: "", at: "", diagnosis: "" };
    const parcels = new Map();
    const done = new Map();
    const work = createWork(root, {
        render,
        look,
        refusals: {
            unknown_hardware: "This device is not registered here.",
            step_not_possible: "Somebody did this before, or it is not possible yet.",
            no_such_spare: "This is no spare of the same kind at your place.",
            tag_taken: "This asset tag is registered already.",
        },
        me: operations.me,
        createIdempotencyKey: operations.createIdempotencyKey,
    });
    const { el, mark, button, input, choice, part } = work;
    work.add("cases", "dc-work-card");
    if (can("hardware.report"))
        work.add("fault", "dc-work-card");
    work.add("devices", "dc-work-card");
    if (can("hardware.register"))
        work.add("register", "dc-work-card");
    const at = () => new Date((operations.now ?? Date.now)()).toISOString();
    async function look() {
        const mine = ++latest;
        try {
            const found = await operations.read();
            if (work.closed() || mine !== latest)
                return;
            board = found;
            trouble = null;
        }
        catch (error) {
            if (work.closed() || mine !== latest)
                return;
            trouble = refusal(error) ?? "No answer. This list may be out of date.";
        }
        render();
    }
    function register() {
        const { tag, kind, state } = fresh;
        if (!tag.trim() || !kind) {
            work.invalid("register", "Enter the asset tag and the kind.");
            return;
        }
        const body = {
            recorded_at: at(),
            asset_tag: tag,
            kind: kind,
            state: state,
        };
        void work.submit("register", async (key) => {
            await operations.register({ key, body });
            fresh.tag = "";
            return `${tag.trim().toUpperCase()} is registered.`;
        });
    }
    function report() {
        const when = work.moment(fault.at);
        const diagnosis = toCode(fault.diagnosis);
        if (!fault.tag || !when || !diagnosis) {
            work.invalid("fault", "Choose the device, and enter when it failed and what is wrong.");
            return;
        }
        const body = {
            recorded_at: at(),
            asset_tag: fault.tag,
            fault_at: when,
            diagnosis,
        };
        void work.submit("fault", async (key) => {
            await operations.report({ key, body });
            fault.tag = fault.at = fault.diagnosis = "";
            return `The fault of ${body.asset_tag} is reported. Use a spare or paper until the replacement arrives.`;
        });
    }
    const parcel = (id) => {
        const found = parcels.get(id) ?? { tag: "", courier: "", eta: "" };
        parcels.set(id, found);
        return found;
    };
    function replace(one) {
        const { tag, courier, eta } = parcel(one.case_id);
        const due = work.moment(eta);
        if (!tag || !courier.trim() || !due) {
            work.invalid("cases", "Choose the spare, and enter the courier and when it arrives.");
            return;
        }
        const body = { recorded_at: at(), asset_tag: tag, courier, eta: due };
        void work.submit("cases", async (key) => {
            await operations.replace({ key, case_id: one.case_id, body });
            return `${tag} is on its way.`;
        });
    }
    function close(one) {
        const found = done.get(one.case_id) ?? new Set();
        if (TESTS[one.kind].some(([name]) => !found.has(name))) {
            work.invalid("cases", "Do each test with the replacement first.");
            return;
        }
        const body = { recorded_at: at() };
        for (const name of found)
            body[name] = true;
        void work.submit("cases", async (key) => {
            await operations.close({ key, case_id: one.case_id, body });
            return `${one.replacement_tag} is in use.`;
        });
    }
    function steps(item, one, busy) {
        const id = one.case_id;
        if (can("hardware.supply") && !one.sent_at && !one.settled) {
            if (!one.acknowledged_at)
                item.appendChild(button("I take care of it", "acknowledge", one.asset_tag, () => {
                    const body = { recorded_at: at() };
                    void work.submit("cases", async (key) => {
                        await operations.acknowledge({ key, case_id: id, body });
                        return `The centre sees that somebody takes care of ${one.asset_tag}.`;
                    });
                }, busy));
            const held = parcel(id);
            const spares = (board?.hardware ?? []).filter((h) => h.state === "spare" && h.kind === one.kind);
            if (!spares.length)
                item.appendChild(el("p", "dc-work-bad-text", `You have no spare ${one.kind}. Call another depot.`));
            else {
                const name = one.asset_tag.toLowerCase();
                item.appendChild(choice("Spare", `spare-${name}`, held.tag, [PICK, ...spares.map((h) => [h.asset_tag, h.asset_tag])], (value) => (held.tag = value), busy));
                item.appendChild(input("Courier", `courier-${name}`, held.courier, (value) => (held.courier = value), { disabled: busy }));
                item.appendChild(input("Arrives at", `eta-${name}`, held.eta, (value) => (held.eta = value), { type: "datetime-local", disabled: busy }));
                item.appendChild(button("Send this spare", "replace", one.asset_tag, () => replace(one), busy));
            }
        }
        if (one.here && can("hardware.report") && one.sent_at && !one.closed_at) {
            const found = done.get(id) ?? new Set();
            done.set(id, found);
            for (const [name, text] of TESTS[one.kind])
                item.appendChild(button(found.has(name) ? `✓ ${text}` : text, `test-${name}`, one.asset_tag, () => {
                    if (!found.delete(name))
                        found.add(name);
                    render();
                }, busy));
            item.appendChild(button("The replacement works", "tested", one.asset_tag, () => close(one), busy));
        }
        if (one.here && can("hardware.register") && !one.settled)
            for (const [outcome, text] of [
                ["returned", "The faulty one was sent back"],
                ["quarantined", "The faulty one is locked away"],
            ])
                item.appendChild(button(text, outcome, one.asset_tag, () => {
                    const body = { recorded_at: at(), outcome };
                    void work.submit("cases", async (key) => {
                        await operations.settle({ key, case_id: id, body });
                        return `${one.asset_tag} is settled.`;
                    });
                }, busy));
    }
    function render() {
        if (work.closed())
            return;
        const busy = work.busy("cases");
        const tests = [...done].map(([id, found]) => [id, [...found]]);
        part("cases", [board, trouble, tests, busy], (card) => {
            card.appendChild(el("h2", undefined, "Devices that failed"));
            card.appendChild(button("Look again", "hardware-refresh", "true", () => void look(), busy));
            work.result(card, "cases");
            if (trouble) {
                const node = el("p", "dc-work-note dc-work-bad", trouble);
                node.setAttribute("role", "alert");
                card.appendChild(node);
            }
            for (const tablet of board?.silent ?? []) {
                const node = el("p", "dc-work-note dc-work-bad", `Tablet ${tabletCode(tablet.device_id)} had no contact since ${clock(tablet.last_contact)}. Ask the centre, and tell the regional duty lead.`);
                node.setAttribute("role", "alert");
                mark(node, "silent", tabletCode(tablet.device_id));
                card.appendChild(node);
            }
            if (board && !board.cases.length)
                card.appendChild(el("p", undefined, "Nothing is broken."));
            for (const one of board?.cases ?? []) {
                const item = el("div", "dc-work-item");
                mark(item, "case", one.asset_tag);
                item.appendChild(el("strong", undefined, `${KINDS[one.kind]} ${one.asset_tag}${one.here ? "" : ` at ${one.place ?? "another place"}`}: ${fromCode(one.diagnosis)}`));
                const facts = [
                    `Failed ${clock(one.fault_at)}, reported ${clock(one.reported_at)}.`,
                    one.acknowledged_at
                        ? `Taken care of since ${clock(one.acknowledged_at)}.`
                        : "Nobody has taken it up yet.",
                    one.sent_at
                        ? `${one.replacement_tag} comes with ${one.courier}, expected ${clock(one.eta)}.`
                        : "",
                    one.closed_at ? `Replaced and tested ${clock(one.closed_at)}.` : "",
                    one.settled
                        ? `The faulty one was ${one.settled === "returned" ? "sent back" : "locked away"}.`
                        : "",
                ];
                item.appendChild(el("p", undefined, facts.filter(Boolean).join(" ")));
                if (one.late) {
                    const node = el("p", "dc-work-bad-text", one.late === "replace"
                        ? "Late: no tested replacement within 24 hours."
                        : "Late: not taken up within 30 minutes.");
                    mark(node, "late", one.late);
                    item.appendChild(node);
                }
                steps(item, one, busy);
                card.appendChild(item);
            }
        });
        const usable = (board?.hardware ?? []).filter((h) => h.state === "in_use" || h.state === "spare");
        const reporting = work.busy("fault");
        part("fault", [usable, reporting], (card) => {
            card.appendChild(el("h2", undefined, "Report a broken device"));
            work.result(card, "fault");
            card.appendChild(choice("Device", "fault-tag", fault.tag, [
                PICK,
                ...usable.map((h) => [h.asset_tag, `${KINDS[h.kind]} ${h.asset_tag}`]),
            ], (value) => (fault.tag = value), reporting));
            card.appendChild(input("Failed at", "fault-at", fault.at, (value) => (fault.at = value), { type: "datetime-local", disabled: reporting }));
            card.appendChild(input("What is wrong", "fault-diagnosis", fault.diagnosis, (value) => (fault.diagnosis = value), { disabled: reporting, code: true }));
            card.appendChild(button("Report it", "report", "true", report, reporting));
        });
        part("devices", board?.hardware, (card) => {
            card.appendChild(el("h2", undefined, "Devices at this place"));
            if (board && !board.hardware.length)
                card.appendChild(el("p", undefined, "None is registered."));
            const list = el("ul", "dc-work-list");
            for (const h of board?.hardware ?? []) {
                const item = el("li", "dc-work-item", `${KINDS[h.kind]} ${h.asset_tag}, ${STATES[h.state]}`);
                mark(item, "device-tag", `${h.asset_tag}/${h.state}`);
                list.appendChild(item);
            }
            card.appendChild(list);
        });
        const adding = work.busy("register");
        part("register", adding, (card) => {
            card.appendChild(el("h2", undefined, "Register a device"));
            work.result(card, "register");
            card.appendChild(input("Asset tag", "new-tag", fresh.tag, (value) => (fresh.tag = value), {
                disabled: adding,
            }));
            card.appendChild(choice("Kind", "new-kind", fresh.kind, [PICK, ...Object.entries(KINDS)], (value) => (fresh.kind = value), adding));
            card.appendChild(choice("Now", "new-state", fresh.state, [
                ["in_use", "In use"],
                ["spare", "Spare"],
            ], (value) => (fresh.state = value), adding));
            card.appendChild(button("Register it", "register", "true", register, adding));
        });
    }
    render();
    void look();
    return work.close;
}
