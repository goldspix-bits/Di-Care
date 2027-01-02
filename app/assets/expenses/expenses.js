import { minor, money } from "../rates/money.js";
import { createWork } from "../shell/work.js";
import { fromCode, refusal, toCode } from "../shell/words.js";
const VERDICTS = [
    ["approve", "Approve"],
    ["return", "Send back"],
    ["reject", "Reject"],
];
const STATES = {
    open: "waits for a decision",
    returned: "sent back to correct",
    rejected: "rejected",
    approved: "approved",
};
const EXPORTS = {
    pending: "Not in the ledger yet.",
    delayed: "The ledger has it, but has not decided.",
    accepted: "In the ledger.",
    rejected: "The ledger refused it.",
    reversed: "Taken back in the ledger.",
};
/** Bills of this place. One person enters a bill, another one decides on it. */
export function mountExpenses(root, operations) {
    const { can } = operations;
    let found = null;
    let trouble = null;
    let latest = 0;
    let confirming = false;
    let why = "";
    let undoing = "";
    let shown = null;
    let photo = null;
    let proposal = null;
    const draft = {
        source: "",
        supplier: "",
        billed_on: "",
        amount: "",
        asset: "",
    };
    const work = createWork(root, {
        render,
        look,
        me: operations.me,
        createIdempotencyKey: operations.createIdempotencyKey,
        refusals: {
            duplicate_source: "This bill number is open or in the ledger already.",
            over_limit: "This amount is over the limit for this place.",
            policy_missing: "No limit is set for this place. Ask the administrator.",
            billed_in_future: "The date of the bill is in the future.",
            unknown_file_type: "Use a photo (JPEG, PNG, WebP) or a PDF.",
            photo_unreadable: "This photo cannot be read. Take it again.",
            file_too_large: "This file is too large. The most is 5 MB.",
            already_decided: "Somebody decided this before.",
            already_requested: "Taking this back waits for a decision already.",
            not_independent: "Somebody else has to decide this.",
            not_accepted: "The ledger has not accepted it, so nothing can be undone.",
            step_up_required: "Confirm with your second factor again.",
        },
    });
    const { el, mark, button, input, part } = work;
    if (can("finance.expense.request")) {
        work.add("photo", "dc-work-card");
        work.add("enter", "dc-work-card");
    }
    work.add("list", "dc-work-card");
    const at = () => new Date((operations.now ?? Date.now)()).toISOString();
    async function look() {
        const mine = ++latest;
        try {
            const answer = await operations.read();
            if (work.closed() || mine !== latest)
                return;
            found = answer;
            trouble = null;
        }
        catch (error) {
            if (work.closed() || mine !== latest)
                return;
            trouble = refusal(error) ?? "No answer. This list may be out of date.";
        }
        render();
    }
    function hide() {
        if (shown)
            operations.hide(shown.url);
        shown = null;
    }
    async function show(evidence_id) {
        hide();
        try {
            const url = await operations.show(evidence_id);
            if (work.closed())
                return operations.hide(url);
            hide();
            shown = { id: evidence_id, url };
        }
        catch (error) {
            if (work.closed())
                return;
            work.invalid("list", refusal(error) ?? "No answer. The photo could not be shown.");
        }
        render();
    }
    function send(file) {
        if (!file)
            return;
        const occurred_at = at();
        let small = null;
        void work.submit("photo", async (key) => {
            try {
                // A second try sends exactly the same bytes.
                small ??= await operations.shrink(file);
            }
            catch {
                // Nothing went out, so this is a refusal and not a lost answer.
                throw { status: 422, detail: { code: "photo_unreadable" } };
            }
            const { evidence } = await operations.keep({
                key,
                occurred_at,
                body: small,
            });
            photo = {
                id: evidence.evidence_id,
                type: evidence.media_type,
                before: evidence.seen_before !== null,
            };
            proposal = null;
            void show(evidence.evidence_id);
            return "The photo is saved. Now enter what stands on it.";
        });
    }
    function propose() {
        const body = { requested_at: at(), evidence_id: photo.id };
        void work.submit("enter", async (key) => {
            const { photo: read } = await operations.propose({ key, body });
            if (photo?.id !== body.evidence_id)
                return "This was read from another photo. Read the bill again.";
            if (read.outcome !== "proposed")
                return "This bill cannot be read here. Enter it by hand.";
            proposal = read.photo_id;
            const value = (name) => read.fields.find((field) => field.name === name)?.value ?? "";
            const inRupees = ["", "INR"].includes(value("currency"));
            Object.assign(draft, {
                source: value("source_ref"),
                supplier: value("supplier"),
                billed_on: value("billed_on"),
                // An amount in another currency is never taken over as rupees.
                amount: inRupees ? value("amount") : "",
                asset: value("asset"),
            });
            return "Proposed only. Compare each value with the photo before you send it.";
        });
    }
    /** Keeps what the person corrected. The bill is entered in any case. */
    async function confirm(body, sent) {
        if (!proposal || !body.facts)
            return;
        const photo_id = proposal;
        proposal = null;
        await operations
            .confirmed({
            key: (operations.createIdempotencyKey ?? (() => crypto.randomUUID()))(),
            photo_id,
            body: {
                reviewed_at: at(),
                decision: "confirmed",
                fields: {
                    source_ref: body.source_ref,
                    supplier: body.facts.supplier,
                    billed_on: body.facts.billed_on,
                    amount: sent,
                    currency: body.currency,
                    asset: body.facts.asset_ref ?? null,
                },
            },
        })
            .catch(() => { });
    }
    function enter() {
        const amount = minor(draft.amount);
        const source = draft.source.trim();
        if (!source || !draft.supplier.trim() || !draft.billed_on || !amount) {
            work.invalid("enter", "Enter the bill number, the supplier, the date and the amount.");
            return;
        }
        const body = {
            requested_at: at(),
            source_ref: source,
            category: "maintenance",
            amount_minor: amount,
            currency: "INR",
            evidence_ref: source,
            facts: {
                supplier: draft.supplier.trim(),
                billed_on: draft.billed_on,
                asset_ref: draft.asset.trim() || null,
                evidence_id: photo?.id ?? null,
            },
        };
        const sent = draft.amount.trim();
        void work.submit("enter", async (key) => {
            await operations.request({ key, body });
            await confirm(body, sent);
            for (const name of Object.keys(draft))
                draft[name] = "";
            photo = null;
            hide();
            return `Bill ${source} waits for a decision.`;
        });
    }
    function undo(expense) {
        const reason = toCode(why);
        if (!reason) {
            work.invalid("list", "Enter why it has to be taken back.");
            return;
        }
        const body = {
            requested_at: at(),
            reason,
            evidence_ref: expense.source_ref,
        };
        void work.submit("list", async (key) => {
            await operations.undo({ key, expense_id: expense.expense_id, body });
            why = undoing = "";
            return "Asked. Somebody else has to approve this.";
        });
    }
    async function decide(expense, verdict) {
        const reason = toCode(why);
        if (!reason) {
            work.invalid("list", "Enter the reason for your decision.");
            return;
        }
        confirming = true;
        work.forget("list");
        // The provider's window opens here, while the click still counts.
        const asked = operations.confirm("finance.expense.decide", `expense/${expense.expense_id}`);
        render();
        let proof_id;
        try {
            proof_id = await asked;
        }
        catch {
            if (work.closed())
                return;
            confirming = false;
            work.invalid("list", "The second factor was not confirmed. Nothing was sent.");
            return;
        }
        if (work.closed())
            return;
        confirming = false;
        const body = { decided_at: at(), verdict, reason, proof_id };
        void work.submit("list", async (key) => {
            await operations.decide({ expense_id: expense.expense_id, key, body });
            why = "";
            hide();
            return verdict === "approve"
                ? "Approved. It goes to the ledger once."
                : verdict === "return"
                    ? "Sent back. The bill can be entered again."
                    : "Rejected.";
        });
    }
    function picture(id, type) {
        if (shown?.id !== id)
            return button("Show the bill", "show", id, () => void show(id));
        if (type === "application/pdf") {
            const link = el("a", undefined, "Save the PDF to read it");
            link.href = shown.url;
            link.download = "bill.pdf";
            return link;
        }
        const image = el("img");
        image.src = shown.url;
        image.alt = "The bill";
        image.style.maxWidth = "100%";
        mark(image, "bill", id);
        return image;
    }
    function render() {
        if (work.closed())
            return;
        const sending = work.busy("photo");
        part("photo", [photo, shown, sending], (card) => {
            card.appendChild(el("h2", undefined, "Photo of the bill"));
            work.result(card, "photo");
            const label = el("label", undefined, "Take or choose a photo, or a PDF ");
            const file = el("input");
            file.type = "file";
            file.accept = "image/jpeg,image/png,image/webp,application/pdf";
            file.disabled = sending;
            mark(file, "field-photo");
            file.addEventListener("change", () => send(file.files?.[0]));
            label.appendChild(file);
            card.appendChild(label);
            if (!photo)
                return;
            if (photo.before) {
                const node = el("p", "dc-work-note dc-work-bad", "This file was sent before. Check that the bill is not entered already.");
                node.setAttribute("role", "alert");
                mark(node, "seen-before");
                card.appendChild(node);
            }
            card.appendChild(picture(photo.id, photo.type));
        });
        const entering = work.busy("enter");
        part("enter", [entering, photo], (card) => {
            card.appendChild(el("h2", undefined, "Enter a maintenance bill"));
            work.result(card, "enter");
            if (!photo)
                card.appendChild(el("p", undefined, "Without a photo, keep the paper bill."));
            if (photo)
                card.appendChild(button("Read the bill for me", "propose", "true", propose, entering));
            for (const [label, name, type] of [
                ["Bill number", "source", "text"],
                ["Supplier", "supplier", "text"],
                ["Date of the bill", "billed_on", "date"],
                ["Amount in rupees", "amount", "text"],
                ["Machine or work order", "asset", "text"],
            ])
                card.appendChild(input(label, name, draft[name], (value) => (draft[name] = value), {
                    type,
                    disabled: entering,
                }));
            card.appendChild(button("Send for a decision", "enter", "true", enter, entering));
        });
        const busy = work.busy("list") || confirming;
        part("list", [found, trouble, confirming, busy, shown, undoing], (card) => {
            card.appendChild(el("h2", undefined, "Bills"));
            card.appendChild(button("Look again", "look", "true", () => void look(), busy));
            work.result(card, "list");
            if (trouble) {
                const node = el("p", "dc-work-note dc-work-bad", trouble);
                node.setAttribute("role", "alert");
                card.appendChild(node);
            }
            if (confirming)
                card.appendChild(el("p", "dc-work-note", "Confirm with your second factor in the other window."));
            const all = found?.expenses ?? [];
            if (found && !all.length)
                card.appendChild(el("p", undefined, "There is no bill yet."));
            const decides = can("finance.expense.decide");
            const mine = (e) => e.requested_by === operations.me;
            if (undoing ||
                (decides && all.some((e) => e.state === "open" && !mine(e))))
                card.appendChild(input("Reason", "why", why, (value) => (why = value), {
                    disabled: busy,
                    code: true,
                }));
            const number = new Map(all.map((e) => [e.expense_id, e.source_ref]));
            for (const expense of all) {
                const facts = found.details.find((d) => d.expense_id === expense.expense_id);
                const row = el("div", "dc-work-item");
                mark(row, "expense", `${expense.source_ref}/${expense.state}`);
                row.appendChild(el("strong", undefined, `${expense.reverses_id ? "Take back " : ""}${expense.source_ref}: ${money(expense.amount_minor, expense.currency)}, ${STATES[expense.state]}`));
                const texts = [
                    facts
                        ? `${facts.supplier}, ${facts.billed_on}${facts.asset_ref ? `, for ${facts.asset_ref}` : ""}.`
                        : "",
                    expense.reason
                        ? `Reason: ${fromCode(expense.reason).toLowerCase()}.`
                        : "",
                    expense.decision
                        ? `Decided because: ${fromCode(expense.decision.reason).toLowerCase()}.`
                        : "",
                    expense.export ? EXPORTS[expense.export.status] : "",
                ];
                row.appendChild(el("p", undefined, texts.filter(Boolean).join(" ")));
                if (facts?.similar.length) {
                    const others = facts.similar.map((id) => number.get(id) ?? "an older bill");
                    const node = el("p", "dc-work-note dc-work-bad", `This looks like ${others.join(", ")}. Check that it is not the same bill.`);
                    mark(node, "similar", expense.source_ref);
                    row.appendChild(node);
                }
                if (facts?.evidence_id)
                    row.appendChild(picture(facts.evidence_id, facts.evidence_type));
                if (expense.state === "open" && decides && !mine(expense))
                    for (const [verdict, text] of VERDICTS)
                        row.appendChild(button(text, verdict, expense.source_ref, () => void decide(expense, verdict), busy));
                else if (expense.state === "open")
                    row.appendChild(el("p", undefined, "Somebody else has to decide."));
                if (can("finance.expense.request") &&
                    expense.export?.status === "accepted" &&
                    !expense.reverses_id)
                    row.appendChild(undoing === expense.expense_id
                        ? button("Ask to take it back", "undo", expense.source_ref, () => undo(expense), busy)
                        : button("This is wrong", "wrong", expense.source_ref, () => {
                            undoing = expense.expense_id;
                            render();
                        }, busy));
                card.appendChild(row);
            }
        });
    }
    render();
    void look();
    return () => {
        hide();
        work.close();
    };
}
