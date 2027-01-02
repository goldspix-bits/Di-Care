import { keepFocus } from "./focus.js";
import { named, people } from "./names.js";
import { judged, sessionEnded } from "./unanswered.js";
import { fromCode, refusal, toCode, tooLong } from "./words.js";
import { WORK_STYLES } from "./work-styles.js";
import { chosenMoment, momentOf, momentsOf, tabletZone, typedPart, typedZone, } from "./zone.js";
/** Empty while the code says the same as the text. */
function savedAs(text) {
    const typed = text.trim();
    const kept = fromCode(toCode(typed));
    const over = tooLong(typed);
    if (over)
        return `Too long. Remove ${over} ${over === 1 ? "character" : "characters"}.`;
    if (typed && !kept)
        return "Use letters a to z and numbers.";
    return kept.toLowerCase() === typed.toLowerCase() ? "" : `Saved as: ${kept}`;
}
/**
 * Forms, buttons and commands for one screen.
 *
 * A command is saved only when the server says so. After a lost answer, only the
 * identical request can follow. Looking again keeps typed text and the focus.
 */
export function createWork(root, options) {
    const doc = root.ownerDocument;
    const controller = new AbortController();
    const { signal } = controller;
    const nextKey = options.createIdempotencyKey ?? (() => globalThis.crypto.randomUUID());
    let disposed = false;
    const sent = new Map();
    const said = new Map();
    // Dates and times that were half typed when their part was drawn again.
    const halves = new Set();
    const names = new WeakMap();
    // The drawing helpers.
    function el(tag, className, text) {
        const node = doc.createElement(tag);
        if (className)
            node.className = className;
        if (text !== undefined)
            node.textContent = named(text);
        return node;
    }
    function mark(node, name, value = "true") {
        node.setAttribute(`data-${name}`, value);
    }
    function button(text, name, value, action, disabled = false) {
        const node = el("button", "dc-work-btn", text);
        node.type = "button";
        node.disabled = disabled;
        mark(node, name, value);
        node.addEventListener("click", action, { signal });
        return node;
    }
    function input(text, name, value, keep, options = {}) {
        const label = el("label", "dc-work-field", text);
        const node = el("input");
        node.type = options.type ?? "text";
        const timed = node.type === "datetime-local";
        node.value = timed ? typedPart(value) : value;
        node.disabled = options.disabled ?? false;
        mark(node, `field-${name}`);
        node.addEventListener("input", () => keep(node.value), { signal });
        if (options.changed)
            node.addEventListener("change", options.changed, { signal });
        label.appendChild(node);
        if (node.type === "date" || timed) {
            names.set(node, name);
            node.addEventListener("input", () => halves.delete(name), { signal });
        }
        const unfinished = () => node.validity?.badInput || halves.has(name);
        if (node.type === "date" && halves.has(name))
            label.appendChild(el("span", "dc-work-small", "This date was not complete, so it does not count."));
        if (timed) {
            const zone = el("span", "dc-work-small");
            const twice = el("span");
            // Half a time has no value, so it must not look like one.
            const show = () => {
                const none = node.value && !momentsOf(node.value).length;
                zone.textContent = unfinished()
                    ? "This time is not complete, so it does not count."
                    : none
                        ? "The clocks went forward, so this time did not exist. Enter another one."
                        : `Time zone of this tablet: ${typedZone(node.value)}`;
            };
            const ask = () => {
                twice.replaceChildren();
                const moments = momentsOf(node.value);
                if (moments.length < 2)
                    return;
                twice.appendChild(choice("The clocks went back, so this time came twice.", `which-${name}`, typedPart(value) === node.value ? chosenMoment(value) : "", [
                    ["", "Choose which one it was"],
                    ...moments.map((one, n) => [
                        one.toISOString(),
                        `${n ? "After" : "Before"} the clocks went back (${tabletZone(one)})`,
                    ]),
                ], (one) => keep(one ? `${node.value}|${one}` : node.value), node.disabled));
            };
            show();
            ask();
            for (const event of ["input", "blur"])
                node.addEventListener(event, show, { signal });
            node.addEventListener("input", () => {
                // What was chosen for the time from before says nothing about this one.
                value = "";
                ask();
            }, { signal });
            label.appendChild(zone);
            // Beside the field, because a label has only one.
            const both = el("div", "dc-work-when");
            both.appendChild(label);
            both.appendChild(twice);
            return both;
        }
        if (options.code) {
            const hint = el("span", "dc-work-small");
            mark(hint, "saved-as", name);
            const show = () => {
                hint.textContent = savedAs(node.value);
            };
            show();
            node.addEventListener("input", show, { signal });
            label.appendChild(hint);
        }
        return label;
    }
    function choice(text, name, value, options, keep, disabled = false) {
        const label = el("label", "dc-work-field", text);
        const node = el("select");
        node.disabled = disabled;
        mark(node, `field-${name}`);
        // What is shown is what will be sent, also if the list has changed meanwhile.
        if (value && !options.some(([code]) => code === value))
            options = [[value, "Your choice is no longer offered"], ...options];
        for (const [code, shown] of options) {
            const option = el("option", undefined, shown);
            option.value = code;
            option.selected = code === value;
            node.appendChild(option);
        }
        node.addEventListener("change", () => keep(node.value), { signal });
        label.appendChild(node);
        return label;
    }
    // One of the known names. Where nothing has a name, its number is typed.
    function pick(text, typed, name, value, known, keep, disabled = false) {
        return known.length
            ? choice(text, name, value, [["", "Choose"], ...known], keep, disabled)
            : input(`${text} (${typed})`, name, value, (value) => keep(value.trim()), { disabled });
    }
    function ownerFields(name, held, disabled) {
        const row = el("div", "dc-work-row");
        row.appendChild(pick("Owner", "person ID", `owner-${name}`, held.owner, people(), (value) => {
            held.owner = value;
        }, disabled));
        row.appendChild(button("Me", "owner-me", name, () => {
            held.owner = options.me;
            drawn.clear();
            options.render();
        }, disabled));
        row.appendChild(input("Due", `due-${name}`, held.due, (value) => {
            held.due = value;
        }, { type: "datetime-local", disabled }));
        return row;
    }
    // Each part is redrawn only when what it shows has changed. Typing survives.
    const drawn = new Map();
    const parts = new Map();
    function part(name, shows, build) {
        const found = parts.get(name);
        if (!found)
            return;
        const signature = JSON.stringify([shows, sent.get(name), said.get(name)]);
        if (drawn.get(name) === signature)
            return;
        drawn.set(name, signature);
        const [card, focusKept] = found;
        for (const field of halfIn(card))
            halves.add(field);
        focusKept(() => {
            card.replaceChildren();
            build(card);
        });
    }
    /**
     * Whether a date or a time of this part is only half typed. The browser gives an empty
     * value for it and no event, so the form alone cannot tell it from none. Drawing the
     * part again empties the field, so that is remembered until somebody was told.
     */
    function half(name) {
        const [card] = parts.get(name) ?? [view];
        return halfIn(card).length > 0;
    }
    const halfIn = (card) => Array.from(card.querySelectorAll("input"))
        .filter((node) => /^date/.test(node.type))
        .map((node) => [node, names.get(node) ?? ""])
        .filter(([node, field]) => node.validity?.badInput || halves.has(field))
        .map(([, field]) => field);
    /** Somebody was told, and the note stands beside the field. */
    function excuse(name) {
        const [card] = parts.get(name) ?? [view];
        for (const field of halfIn(card))
            halves.delete(field);
    }
    // Doing.
    async function submit(name, run) {
        const known = sent.get(name);
        if (known && !known.lost)
            return;
        if (!known && half(name)) {
            invalid(name, "A date or a time was not complete, so it does not count. Look at it again.");
            return excuse(name);
        }
        const job = known ?? { key: nextKey(), run, lost: false };
        job.lost = false;
        sent.set(name, job);
        said.delete(name);
        options.render();
        try {
            const text = await job.run(job.key);
            if (disposed)
                return;
            sent.delete(name);
            said.set(name, { ok: true, text });
            options.render();
            await options.look();
        }
        catch (error) {
            if (disposed)
                return;
            job.ended = sessionEnded(error);
            // A repeat may be refused before its turn. That says nothing about the first.
            const open = job.ended || (known !== undefined && !judged(error));
            const text = open ? null : refusal(error, options.refusals);
            if (text === null)
                job.lost = true;
            else {
                sent.delete(name);
                said.set(name, { ok: false, text });
            }
            options.render();
            if (text !== null)
                await options.look();
        }
    }
    function invalid(name, text) {
        said.set(name, { ok: false, text });
        options.render();
    }
    function result(card, name) {
        const job = sent.get(name);
        const text = said.get(name);
        if (job && !job.lost) {
            const node = el("p", "dc-work-note", "Sending. This is not saved yet.");
            node.setAttribute("role", "status");
            mark(node, "sending", name);
            card.appendChild(node);
        }
        else if (job) {
            const node = el("p", "dc-work-note dc-work-bad", job.ended
                ? "Your session ended. This may be saved already. Sign in again and look before you enter it once more."
                : "No answer arrived. Nobody knows yet whether this was saved.");
            node.setAttribute("role", "alert");
            mark(node, "unanswered", name);
            card.appendChild(node);
            card.appendChild(button("Try again (same request)", "retry", name, () => {
                void submit(name, job.run);
            }));
        }
        else if (text) {
            const node = el("p", `dc-work-note ${text.ok ? "dc-work-good" : "dc-work-bad"}`, text.text);
            node.setAttribute("role", text.ok ? "status" : "alert");
            mark(node, text.ok ? "saved" : "refused", name);
            card.appendChild(node);
        }
    }
    const view = el("div", "dc-work");
    root.replaceChildren();
    root.appendChild(el("style", undefined, WORK_STYLES));
    root.appendChild(view);
    /** Parts appear in the order in which they are added. */
    function add(name, className) {
        const card = el("section", className);
        parts.set(name, [card, keepFocus(card)]);
        view.appendChild(card);
    }
    return {
        view,
        el,
        mark,
        button,
        input,
        choice,
        moment: momentOf,
        half,
        excuse,
        ownerFields,
        pick,
        part,
        add,
        submit,
        invalid,
        result,
        busy: (name) => sent.has(name),
        forget: (name) => {
            said.delete(name);
        },
        closed: () => disposed,
        close: () => {
            disposed = true;
            controller.abort();
            root.replaceChildren();
        },
    };
}
