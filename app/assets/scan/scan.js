import { localDate } from "../roster/roster.js";
import { QUANTITY } from "../receiving/lines.js";
import { savedHere } from "../offline/offline.js";
import { elapsed } from "../shell/elapsed.js";
import { keepFocus } from "../shell/focus.js";
import { newKey } from "../shell/keys.js";
import { judged, sessionEnded } from "../shell/unanswered.js";
import { momentsOf, tabletZone, typedZone } from "../shell/zone.js";
import { formatStockError, isByoComplete, labelNote, normalizeCode, REFUSED_FOR_GOOD, REFUSED_FOR_NOW, serialHardStopReason, } from "./contract.js";
import { watchTyping } from "./typing.js";
const SCAN_STYLES = `
.dc-scan {
  --dc-bg: #f4f7f9;
  --dc-surface: #ffffff;
  --dc-border: #d5dde5;
  --dc-text: #14212e;
  --dc-muted: #526375;
  --dc-accent: #0b5cab;
  --dc-ok-bg: #e6f4ea;
  --dc-ok-fg: #137333;
  --dc-warn-bg: #fef7e0;
  --dc-warn-fg: #8c5a00;
  --dc-err-bg: #fce8e6;
  --dc-err-fg: #a50e0e;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-scan *, .dc-scan *::before, .dc-scan *::after { box-sizing: border-box; }
.dc-scan-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-scan-grid {
    grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
    align-items: start;
  }
}
.dc-scan-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-scan-card h2, .dc-scan-card h3 { margin: 0 0 12px 0; font-size: 1rem; font-weight: 650; }
.dc-scan-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.dc-scan-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.dc-scan-field label { font-size: 0.85rem; color: var(--dc-muted); font-weight: 600; }
.dc-scan input[type="text"], .dc-scan select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 0.92rem;
  background: #fff;
  color: var(--dc-text);
}
.dc-scan-btn {
  appearance: none;
  border: 1px solid var(--dc-border);
  background: var(--dc-surface);
  color: var(--dc-text);
  border-radius: 8px;
  padding: 8px 14px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
}
.dc-scan-btn-primary { background: var(--dc-accent); border-color: var(--dc-accent); color: #fff; }
.dc-scan-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-scan-btn:focus-visible, .dc-scan input:focus-visible, .dc-scan select:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-scan-badge {
  flex: none;
  white-space: nowrap;
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
}
.dc-scan-badge-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-scan-badge-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-scan-badge-err { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-scan-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
  border: 1px solid var(--dc-border);
  background: #fafbfc;
}
.dc-scan-banner-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); border-color: #f3d78a; }
.dc-scan-banner-err { background: var(--dc-err-bg); color: var(--dc-err-fg); border-color: #f5c2c7; }
.dc-scan-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border-color: #b7dfbf; }
.dc-scan-list { list-style: none; padding: 0; margin: 8px 0 0 0; display: flex; flex-direction: column; gap: 8px; }
.dc-scan-item {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
  word-break: break-word;
}
`;
// After this, a kit can have a newer revision that nobody saw.
const KITS_FOR = 60_000;
// As the server takes in one recording.
const MOST_LINES = 200;
function lotName(use, id) {
    const line = use.components.find((component) => component.lot_id === id);
    return line ? `${line.item_code}, lot ${line.lot_code}` : "dialyzer";
}
export function mountScan(root, operations) {
    const doc = root.ownerDocument;
    const controller = new AbortController();
    const { signal } = controller;
    const focusKept = keepFocus(root);
    const nextKey = operations.createIdempotencyKey ?? newKey;
    const nowIso = operations.now ?? (() => new Date().toISOString());
    let disposed = false;
    let seq = 0;
    // Each read or save of the record gets a number, so an older answer is dropped.
    let useSeq = 0;
    const state = {
        sessionId: operations.sessionId,
        sessionVersion: operations.sessionVersion,
        kits: [],
        selectedRecipeId: null,
        serialQuery: operations.serial ?? "",
        serial: null,
        serialFrom: "server",
        refused: [],
        capture: operations.serial ? "manual" : "barcode",
        captureReason: operations.serial ? "Photo of the label" : "",
        typed: operations.serial !== undefined,
        byoSerialMatches: false,
        byoModelMatches: false,
        byoNotExpired: false,
        lotQuery: "",
        lotCode: "",
        lotsNext: [],
        lotMatches: [],
        selectedLotId: null,
        componentQty: "",
        substitutedFor: "",
        substitutionReason: "",
        components: [],
        leftover: [],
        usedAt: "",
        halfTime: false,
        whichTime: "",
        pendingKey: null,
        pendingOccurredAt: null,
        lastError: null,
        lastErrorRetry: null,
        lastErrorHardStop: false,
        lotRefused: false,
        kitProblem: null,
        kitsUnread: null,
        notice: null,
        recordedUse: null,
        useRead: "asking",
        savedUnseen: false,
        replacing: false,
        replaceReason: "",
        replaces: null,
        busy: false,
    };
    // The code on screen came from a photo until somebody scans or types one.
    let photo = operations.serial !== undefined;
    const unanswered = operations.unanswered;
    const kept = unanswered?.get(state.sessionId);
    if (kept && !kept.pendingKey) {
        // Nothing was sent, so only what was scanned is left. The rest is asked again. A
        // replacement begins again too, since another dialyzer can be on record by now.
        Object.assign(state, {
            refused: kept.refused,
            selectedRecipeId: kept.selectedRecipeId,
            lotQuery: kept.lotQuery,
            lotCode: kept.lotCode,
            lotsNext: kept.lotsNext,
            lotMatches: kept.lotMatches,
            selectedLotId: kept.selectedLotId,
            componentQty: kept.componentQty,
            substitutedFor: kept.substitutedFor,
            substitutionReason: kept.substitutionReason,
            kitProblem: kept.kitProblem,
            components: kept.components,
            leftover: kept.leftover,
            usedAt: kept.usedAt,
            halfTime: kept.halfTime,
            whichTime: kept.whichTime,
        });
    }
    else if (kept) {
        // Which use is on record can have changed since, so it is asked for again.
        // A kit can have a newer revision, so they are read again too.
        Object.assign(state, kept, {
            kits: [],
            recordedUse: null,
            useRead: "asking",
        });
        photo = false;
    }
    function el(tag, className, text) {
        const node = doc.createElement(tag);
        if (className)
            node.className = className;
        if (text !== undefined)
            node.textContent = text;
        return node;
    }
    function clearPending() {
        state.pendingKey = null;
        state.pendingOccurredAt = null;
        // Only a repeat has to name the version of its first try.
        state.sessionVersion = Math.max(state.sessionVersion, operations.sessionVersion);
    }
    // The server may have what was sent, so it stays as it is until that is known.
    function unsettled() {
        return state.pendingKey !== null && state.lastErrorRetry === "same_key";
    }
    function dropSerial() {
        clearPending();
        state.serial = null;
        state.byoSerialMatches = false;
        state.byoModelMatches = false;
        state.byoNotExpired = false;
    }
    const serialKey = () => `serial/${state.serial?.serial.toUpperCase()}`;
    /** The latest day that it can have been anywhere at that time. */
    const latestDay = (typed) => {
        const moments = momentsOf(typed).map((one) => one.getTime());
        const known = moments.map((one) => operations.dayOf?.(new Date(one).toISOString()) ?? null);
        if (known.length && known.every((day) => day !== null))
            return known.sort().at(-1);
        return moments.length
            ? new Date(Math.max(...moments) + 14 * 3_600_000)
                .toISOString()
                .slice(0, 10)
            : null;
    };
    /** The copy on this tablet names both, so nobody has to wait for the server. */
    function ofAnother() {
        const mine = operations.patientOf?.(state.sessionId) ?? null;
        const theirs = state.serial?.patient_id ?? null;
        if (mine === null || theirs === null || mine === theirs)
            return;
        state.refused.push({
            what: serialKey(),
            code: "wrong_patient",
            usedAt: "",
        });
    }
    /** Another look, or another lot, changes nothing about what was refused for good. */
    function stillRefused() {
        const here = [
            { what: serialKey(), expiry: state.serial?.expiry, field: "serial" },
            ...state.components.map(({ lot }, n) => ({
                what: `lot/${lot.lot_id}`,
                expiry: lot.expiry,
                field: `kit.components.${n}`,
            })),
        ];
        // One that is too old for one day can fit an earlier one.
        const day = state.usedAt ? latestDay(state.usedAt) : null;
        const fits = (expiry, refusedAt) => day !== null &&
            (refusedAt === "" || state.usedAt < refusedAt) &&
            !!expiry &&
            day <= expiry;
        for (const { what, expiry, field } of here) {
            const found = state.refused.find((one) => one.what === what &&
                (REFUSED_FOR_GOOD.has(one.code) || state.serial?.copied === true) &&
                !(one.code === "lot_expired" && fits(expiry, one.usedAt)));
            if (!found)
                continue;
            if (field === "serial")
                state.serialFrom = "before";
            state.lastError = formatStockError({
                status: 409,
                detail: { code: found.code, fields: [field] },
            }).message;
            state.lastErrorRetry = "never";
            state.lastErrorHardStop = true;
            state.lotRefused = field !== "serial";
            return true;
        }
        return false;
    }
    function expiries() {
        return [
            // Staff read the label of what a patient brings.
            {
                what: serialKey(),
                expiry: state.serial?.owner === "BYO" ? null : state.serial?.expiry,
            },
            ...state.components.map(({ lot }) => ({
                what: `lot/${lot.lot_id}`,
                expiry: lot.expiry,
            })),
        ].flatMap(({ what, expiry }) => (expiry ? [{ what, expiry }] : []));
    }
    /** Without a connection, nobody else says so before the recording counts. */
    function expired(day) {
        const found = expiries().filter(({ expiry }) => expiry < day);
        for (const { what } of found)
            state.refused.push({ what, code: "lot_expired", usedAt: state.usedAt });
        return found.length > 0 && stillRefused();
    }
    function setReplacing(on) {
        clearPending();
        photo = false;
        lookedUp = "";
        // What was scanned before somebody chose to replace it still needs a decision.
        const kept = on
            ? {
                leftover: [...state.leftover, ...state.components],
                lotQuery: state.lotQuery,
                lotCode: state.lotCode,
                lotsNext: state.lotsNext,
                lotMatches: state.lotMatches,
                selectedLotId: state.selectedLotId,
                kitProblem: state.kitProblem,
                usedAt: state.usedAt,
                halfTime: state.halfTime,
                whichTime: state.whichTime,
            }
            : {};
        Object.assign(state, {
            replacing: on,
            replaceReason: "",
            replaces: on
                ? (state.recordedUse?.replacements?.at(-1)?.serial ??
                    state.recordedUse?.serial ??
                    null)
                : null,
            serialQuery: "",
            serial: null,
            capture: "barcode",
            captureReason: "",
            typed: false,
            byoSerialMatches: false,
            byoModelMatches: false,
            byoNotExpired: false,
            components: [],
            leftover: [],
            lotQuery: "",
            lotCode: "",
            lotsNext: [],
            lotMatches: [],
            selectedLotId: null,
            usedAt: "",
            halfTime: false,
            whichTime: "",
            lastError: null,
            lastErrorRetry: null,
            lastErrorHardStop: false,
            kitProblem: null,
            notice: null,
            ...kept,
        });
        render();
        if (on)
            focusSelector('[data-scan-serial-input="true"]');
    }
    // A refused lot stops only that kit. Any other stop is about the dialyzer.
    function kitChanged() {
        clearPending();
        if (state.lastErrorHardStop && !state.lotRefused)
            return;
        state.lastError = null;
        state.lastErrorRetry = null;
        state.lastErrorHardStop = false;
        stillRefused();
    }
    function focusSelector(selector) {
        if (disposed)
            return;
        const node = root.querySelector?.(selector);
        if (node && typeof node.focus === "function")
            node.focus();
    }
    let kitsRead = false;
    let kitsCopied = false;
    let kitsAge = () => 0;
    const kitsOld = () => kitsCopied || kitsAge() > KITS_FOR;
    /** What was planned with a kit that is no longer offered is decided again. */
    function kitGone() {
        if (!kitsRead || state.busy || state.pendingKey)
            return;
        if (!state.selectedRecipeId || selectedRecipe())
            return;
        state.selectedRecipeId = null;
        state.leftover.push(...state.components);
        state.components = [];
        chooseLot(state.selectedLotId);
        state.lastError ??= "This kit has changed. Choose the kit again.";
    }
    async function loadInitialKits() {
        const age = elapsed(() => Date.parse(nowIso()));
        try {
            const res = await operations.readKits();
            if (disposed)
                return;
            state.kits = res.kits;
            kitsRead = true;
            kitsCopied = res.copied === true;
            kitsAge = age;
            state.kitsUnread = null;
            if (!state.selectedRecipeId && res.kits.length > 0) {
                state.selectedRecipeId = res.kits[0].recipe_id;
            }
            render();
        }
        catch (err) {
            if (disposed)
                return;
            state.kitsUnread = `The kits could not be read. ${formatStockError(err).message}`;
            render();
        }
    }
    // Counts what was read, so that a slower answer to a command does not replace it.
    let usesRead = 0;
    // The last use that any request brought, and the last request that was already made then.
    let known = { at: 0, text: "" };
    async function loadRecordedUse() {
        const mine = ++useSeq;
        try {
            const use = await operations.readUse({ session_id: state.sessionId });
            if (disposed)
                return;
            const text = JSON.stringify(use);
            const before = known;
            known = { at: useSeq, text };
            if (mine !== useSeq) {
                // Which of two answers the server read later is not known, so it is asked again.
                const shown = JSON.stringify(state.recordedUse);
                if (state.useRead === "answered" && shown !== text)
                    lookForUse();
                return;
            }
            if (mine <= before.at && before.text !== text)
                return loadRecordedUse();
            usesRead += 1;
            state.recordedUse = use;
            state.useRead = "answered";
            state.savedUnseen = false;
        }
        catch (err) {
            if (disposed || mine !== useSeq)
                return;
            const none = formatStockError(err).code === "use_not_recorded";
            // It was read before the use that an earlier request found.
            if (none && mine <= known.at)
                return loadRecordedUse();
            state.useRead = none && !state.savedUnseen ? "answered" : "unknown";
        }
        render();
    }
    function lookForUse() {
        // What was read before is not shown as the present one while nobody knows.
        state.recordedUse = null;
        state.useRead = "asking";
        render();
        void loadRecordedUse();
    }
    /** It is saved, and only the server knows which dialyzer is on record by now. */
    async function readAfterSaving() {
        state.recordedUse = null;
        state.useRead = "asking";
        state.savedUnseen = true;
        render();
        await loadRecordedUse();
    }
    function selectedRecipe() {
        return (state.kits.find((kit) => kit.recipe_id === state.selectedRecipeId) ?? null);
    }
    function selectedLot() {
        return (state.lotMatches.find((lot) => lot.lot_id === state.selectedLotId) ?? null);
    }
    // The planned amount, or nothing: staff enter what the kit does not say.
    function chooseLot(id) {
        if (id !== state.selectedLotId) {
            state.substitutedFor = "";
            state.substitutionReason = "";
        }
        state.selectedLotId = id;
        const lot = selectedLot();
        state.componentQty =
            selectedRecipe()?.components.find((c) => c.item_id === lot?.item_id)
                ?.quantity ?? "";
    }
    // An item outside the kit must name the planned item it stands in for.
    function needsSubstitution(lot) {
        return !selectedRecipe()?.components.some((c) => c.item_id === lot.item_id);
    }
    const typing = watchTyping();
    // What is changed in it is no scan.
    typing.changed(state.serialQuery);
    // The last code that was looked up. A reason belongs to one serial only.
    let lookedUp = (state.serial?.serial ??
        operations.serial ??
        "").toUpperCase();
    async function lookupSerial(code) {
        const trimmed = code.trim();
        if (!trimmed || disposed || state.busy)
            return;
        const mySeq = ++seq;
        const typed = photo || typing.byHand();
        typing.changed("");
        if (photo)
            photo = false;
        if (typed)
            state.capture = "manual";
        else if (state.typed) {
            state.capture = "barcode";
            state.captureReason = "";
        }
        state.typed = typed;
        const same = trimmed.toUpperCase();
        if (lookedUp && lookedUp !== same)
            state.captureReason = "";
        lookedUp = same;
        state.busy = true;
        state.serialQuery = "";
        state.lastError = null;
        state.lastErrorHardStop = false;
        state.notice = null;
        clearPending();
        render();
        try {
            const view = await operations.readSerial({ serial: trimmed });
            if (disposed || mySeq !== seq)
                return;
            state.busy = false;
            state.serial = view;
            state.serialFrom = view.copied ? "copy" : "server";
            ofAnother();
            stillRefused();
            takenMeanwhile();
            state.serialQuery = "";
            state.byoSerialMatches = false;
            state.byoModelMatches = false;
            state.byoNotExpired = false;
            render();
            focusSelector(serialHardStopReason(view) && !state.lotQuery
                ? '[data-scan-serial-input="true"]'
                : '[data-scan-lot-input="true"]');
            nextLot();
        }
        catch (err) {
            if (disposed || mySeq !== seq)
                return;
            state.busy = false;
            state.serial = null;
            const formatted = formatStockError(err);
            state.lastError = formatted.message;
            state.lastErrorRetry = formatted.retryable;
            state.lastErrorHardStop = formatted.hardStop;
            render();
            if (!state.lotQuery)
                focusSelector('[data-scan-serial-input="true"]');
            nextLot();
        }
    }
    // A scanner does not wait for the server, so its next code has to find the field.
    const lookingUp = () => state.busy && state.pendingKey === null;
    /** `queued` codes come from the list or are tried again, so the field has another one. */
    async function lookupLot(code, queued = false) {
        const trimmed = code.trim();
        if (!trimmed || disposed || (state.busy && !lookingUp()))
            return;
        if (!queued)
            state.lotQuery = "";
        if (state.busy) {
            state.lotsNext.push(trimmed);
            render();
            return;
        }
        // Looking up another one would forget it, and its stock would never be deducted.
        // Two packs have the same code, so each scan counts.
        if (state.lotCode && !queued) {
            state.lotsNext.push(trimmed);
            state.kitProblem = `The lot ${state.lotCode} was not added. Add it, or leave it out if it was not used. After that comes ${state.lotsNext.join(", ")}.`;
            render();
            return;
        }
        const mySeq = ++seq;
        state.busy = true;
        state.lotCode = trimmed;
        // The choice from an earlier code says nothing about this one.
        state.lotMatches = [];
        chooseLot(null);
        state.kitProblem = null;
        if (!state.lastErrorHardStop)
            state.lastError = null;
        render();
        try {
            const res = await operations.findLots({ code: trimmed });
            if (disposed || mySeq !== seq)
                return;
            state.busy = false;
            state.lotMatches = res.lots;
            // A copy can miss another item with this code, so somebody reads the pack.
            chooseLot(res.lots.length === 1 && !res.copied ? res.lots[0].lot_id : null);
            if (res.lots.length === 0) {
                state.kitProblem = `Unknown lot code "${trimmed}" in this scope.`;
            }
            render();
        }
        catch (err) {
            if (disposed || mySeq !== seq)
                return;
            state.busy = false;
            state.lotMatches = [];
            chooseLot(null);
            state.kitProblem = `The lot ${trimmed} could not be looked up. ${formatStockError(err).message}`;
            render();
        }
    }
    function kitFull() {
        if (state.components.length < MOST_LINES)
            return false;
        state.kitProblem = `One recording has at most ${MOST_LINES} lines. Count packs of the same lot together: remove one of its lines, and add it again with the whole quantity.`;
        render();
        return true;
    }
    function addSelectedLot() {
        const lot = selectedLot();
        if (!lot)
            return;
        const qty = state.componentQty.trim();
        if (!qty) {
            state.kitProblem = "Enter the quantity that was used.";
            render();
            return;
        }
        // Without a connection, nobody else says so before the whole recording is refused.
        if (!QUANTITY.test(qty) || !/[1-9]/.test(qty)) {
            state.kitProblem =
                "Enter the quantity as a number above zero, such as 1 or 0.5.";
            render();
            return;
        }
        if (kitFull())
            return;
        if (lot.labelled) {
            state.kitProblem =
                "Each of these has its own label, so it is no part of the kit. Scan that label as the dialyzer, and leave this lot out here.";
            render();
            return;
        }
        const subFor = needsSubstitution(lot) ? state.substitutedFor : "";
        const subReason = normalizeCode(state.substitutionReason);
        if (needsSubstitution(lot) && (!subFor || !subReason)) {
            state.kitProblem =
                "This item is not in the kit. Choose the planned item it replaces and give a reason.";
            render();
            return;
        }
        state.components.push({
            line_id: nextKey(),
            lot_id: lot.lot_id,
            lot_code: lot.lot_code,
            item_code: lot.item_code,
            lot,
            quantity: qty,
            substituted_for: subFor || null,
            substitution_reason: subFor ? subReason : null,
        });
        // A code that was scanned into the field meanwhile has its turn now.
        const next = state.lotQuery.trim();
        if (next)
            state.lotsNext.push(next);
        state.lotQuery = "";
        leaveOut();
        kitChanged();
        render();
        focusSelector('[data-scan-lot-input="true"]');
        nextLot();
    }
    /** As it was, if the kit still plans it. Otherwise it needs its place in this kit. */
    function addAgain(one) {
        const planned = selectedRecipe()?.components ?? [];
        const fits = planned.some((c) => c.item_code === one.item_code);
        const replaces = planned.some((c) => c.item_id === one.substituted_for);
        if (!fits && !replaces && state.lotCode) {
            state.kitProblem = `The lot ${state.lotCode} was not added. Add it, or leave it out if it was not used.`;
            render();
            return;
        }
        if (kitFull())
            return;
        state.leftover = state.leftover.filter((other) => other !== one);
        if (fits)
            state.components.push({
                ...one,
                substituted_for: null,
                substitution_reason: null,
            });
        else if (replaces)
            state.components.push(one);
        else {
            state.lotCode = one.lot_code;
            state.lotMatches = [one.lot];
            chooseLot(one.lot_id);
        }
        kitChanged();
        render();
        nextLot();
    }
    /** A lot that somebody looked up or typed, and that is not in the list yet. */
    function halfAdded() {
        return (state.kitProblem !== null ||
            state.lotCode !== "" ||
            state.lotsNext.length > 0 ||
            state.lotMatches.length > 0 ||
            state.lotQuery.trim() !== "");
    }
    /** Lots that were scanned, and that no recording has yet. */
    function lotsOpen() {
        return (halfAdded() || state.components.length > 0 || state.leftover.length > 0);
    }
    function stopReplacing() {
        if (!lotsOpen())
            return setReplacing(false);
        // They would be gone, and nobody would have said that they were not used.
        state.lastError =
            "Lots are still listed. Record them with the new dialyzer, or take out each one that was not used.";
        render();
    }
    function leaveOut() {
        // What is typed next to a lot that was found is another one.
        if (!state.lotCode)
            state.lotQuery = "";
        state.lotCode = "";
        state.lotMatches = [];
        state.kitProblem = null;
        chooseLot(null);
    }
    function nextLot() {
        if (state.busy || state.lotCode)
            return;
        const code = state.lotsNext.shift();
        if (!code)
            return;
        void lookupLot(code, true);
    }
    /** Another window of this tablet can have used it since the look. */
    function takenMeanwhile() {
        const { serial } = state;
        // What was sent already is only repeated as it was.
        if (!serial || serial.in_use || state.pendingKey)
            return false;
        if (operations.takenHere?.(serial.serial, state.sessionId)) {
            state.serial = { ...serial, in_use: true };
            return true;
        }
        if (!operations.changedHere?.(serial.serial))
            return false;
        dropSerial();
        state.lastError = `The dialyzer ${serial.serial} was used or changed since you looked it up. Scan it again.`;
        state.lastErrorHardStop = false;
        return true;
    }
    const waitsHere = () => operations.waitsHere?.(state.sessionId) ?? false;
    // Once the tablet has an answer, show what the server recorded.
    let waited = waitsHere();
    const hasEnded = () => operations.ended === true ||
        operations.endedHere?.(state.sessionId) === true;
    let ended = hasEnded();
    const unwatch = operations.watchHere?.(() => {
        const before = waited;
        waited = waitsHere();
        if (ended !== hasEnded()) {
            ended = !ended;
            render();
        }
        if (before === waited) {
            if (takenMeanwhile())
                render();
            return;
        }
        // Another window can have put it here.
        if (waited)
            return render();
        // If it did not count, the tablet's own list says why.
        lookForUse();
    });
    /** Drawing the screen again empties a field that holds half a time. */
    function noteHalfTime() {
        const at = root.querySelector("[data-scan-used-at]");
        if (at?.validity?.badInput)
            state.halfTime = true;
    }
    // Only older kits are here, so somebody has to say what was opened.
    let copyAsked = false;
    /** An older kit can have a newer revision. True if it is still offered here. */
    async function checkKits() {
        const mine = ++seq;
        state.busy = true;
        render();
        await loadInitialKits();
        if (disposed || mine !== seq)
            return false;
        state.busy = false;
        render();
        // Something that was scanned meanwhile comes first.
        const more = state.lotsNext.length > 0;
        nextLot();
        return !more && kitsRead && selectedRecipe() !== null;
    }
    async function submitUse(kitsChecked = false) {
        if (disposed || state.busy || waitsHere())
            return;
        const retry = unsettled();
        const readBefore = usesRead;
        if (state.recordedUse && !state.replacing && !retry)
            return;
        if (state.savedUnseen)
            return;
        if (!state.serial || !state.selectedRecipeId)
            return;
        // Only a repeat may name a kit that is no longer offered.
        if (!retry && !selectedRecipe())
            return;
        if (!retry)
            ofAnother();
        if (!retry && stillRefused())
            return render();
        if (state.components.length === 0 && !state.replacing)
            return;
        const reason = normalizeCode(state.replaceReason);
        if (state.replacing && !reason) {
            state.lastError = "Say why the dialyzer is replaced.";
            render();
            return;
        }
        // Without this, the stock of that lot would never be deducted. A repeat sends
        // what was sent.
        if (!retry && halfAdded()) {
            const left = "The last lot was not added. Add it, or leave it out if it was not used.";
            if (!state.kitProblem?.includes(left))
                state.kitProblem = [state.kitProblem, left].filter(Boolean).join(" ");
            render();
            return;
        }
        if (!retry && state.leftover.length > 0) {
            state.lastError =
                "Lots that were added before are still listed. Add each one again, or say that it was not used.";
            render();
            return;
        }
        if (takenMeanwhile() && !state.serial)
            return render();
        const hardStop = serialHardStopReason(state.serial);
        if (hardStop) {
            state.lastError = `HARD STOP: ${hardStop}`;
            state.lastErrorHardStop = true;
            state.lastErrorRetry = "never";
            render();
            return;
        }
        if (state.capture === "manual" && !normalizeCode(state.captureReason)) {
            state.lastError = "Manual capture requires a reason code.";
            render();
            return;
        }
        if (state.serial.owner === "BYO" &&
            !isByoComplete({
                serial_matches: state.byoSerialMatches,
                model_matches: state.byoModelMatches,
                not_expired: state.byoNotExpired,
            })) {
            state.lastError =
                "Patient-owned (BYO) dialyzer requires all three visual confirmations.";
            render();
            return;
        }
        noteHalfTime();
        if (state.halfTime && !state.pendingOccurredAt) {
            state.halfTime = false;
            state.usedAt = "";
            // Drawing again looks at the old field once more.
            const at = root.querySelector("[data-scan-used-at]");
            if (at)
                at.value = "";
            state.lastError =
                "The time was not complete and was removed. Enter it again. If the dialyzer is used now, record it once more.";
            render();
            return;
        }
        // What was sent before the end already has its time.
        if (hasEnded() && !state.usedAt && !state.pendingOccurredAt) {
            state.lastError =
                "This session has ended. Enter when this dialyzer was used.";
            render();
            return;
        }
        if (!retry && kitsOld() && !kitsChecked) {
            if (!(await checkKits()))
                return;
            if (!kitsOld() || state.components.length === 0)
                return submitUse(true);
            copyAsked = true;
            render();
            focusSelector('[data-scan-copied-right="true"]');
            return;
        }
        let typed = "";
        if (state.usedAt && !state.pendingOccurredAt) {
            const moments = momentsOf(state.usedAt).map((one) => one.toISOString());
            typed = moments.length === 1 ? moments[0] : state.whichTime;
            if (!moments.includes(typed)) {
                state.lastError = moments.length
                    ? "The clocks went back, so this time came twice. Choose which one it was."
                    : "The clocks went forward, so this time did not exist. Enter another one.";
                render();
                return;
            }
        }
        if (typed && Date.parse(typed) > Date.parse(nowIso())) {
            state.lastError =
                "This time has not come yet. Enter when the dialyzer was used, or leave it empty for now.";
            render();
            return;
        }
        const occurredAt = state.pendingOccurredAt ?? (typed || nowIso());
        const { start, end } = operations.timesOf?.(state.sessionId) ?? {};
        const outside = start && Date.parse(occurredAt) < Date.parse(start)
            ? "This time is before the treatment began"
            : end && Date.parse(occurredAt) > Date.parse(end)
                ? "This time is after the treatment ended"
                : null;
        if (!retry && outside) {
            state.lastError = `${outside}. Enter when the dialyzer was used.`;
            render();
            return;
        }
        // Without the zone of the centre, only the earliest day of any zone is sure.
        const day = operations.dayOf?.(occurredAt) ??
            new Date(Date.parse(occurredAt) - 12 * 3_600_000)
                .toISOString()
                .slice(0, 10);
        if (!retry && expired(day))
            return render();
        copyAsked = false;
        const key = state.pendingKey ?? nextKey();
        state.pendingKey = key;
        state.pendingOccurredAt = occurredAt;
        state.serialFrom = "before";
        state.busy = true;
        state.lastError = null;
        state.lastErrorHardStop = false;
        state.notice = null;
        const mySeq = ++seq;
        render();
        try {
            const target = {
                session_id: state.sessionId,
                key,
                version: state.sessionVersion,
            };
            const body = {
                occurred_at: occurredAt,
                serial: state.serial.serial,
                serial_version: state.serial.version,
                capture: state.capture,
                capture_reason: state.capture === "manual"
                    ? normalizeCode(state.captureReason)
                    : null,
                byo_check: state.serial.owner === "BYO"
                    ? {
                        serial_matches: true,
                        model_matches: true,
                        not_expired: true,
                    }
                    : null,
                kit: {
                    recipe_id: state.selectedRecipeId,
                    components: state.components.map((c) => ({
                        line_id: c.line_id,
                        lot_id: c.lot_id,
                        quantity: c.quantity,
                        substituted_for: c.substituted_for ?? null,
                        substitution_reason: c.substitution_reason ?? null,
                    })),
                },
            };
            const res = state.replacing && operations.replaceDialyzer
                ? await operations.replaceDialyzer({
                    ...target,
                    body: {
                        ...body,
                        reason,
                        ...(state.replaces ? { replaces: state.replaces } : {}),
                        // Only what was opened in addition.
                        kit: body.kit.components.length ? body.kit : null,
                    },
                })
                : await operations.recordUse({
                    ...target,
                    body,
                    until: expiries()
                        .map(({ expiry }) => expiry)
                        .sort()[0] ?? null,
                });
            if (disposed)
                return;
            if (!savedHere(res))
                state.sessionVersion = Math.max(state.sessionVersion, res.session.version);
            if (mySeq !== seq)
                return;
            state.busy = false;
            // They belong to what was saved now. How the dialyzer was before is over.
            dropSerial();
            Object.assign(state, {
                capture: "barcode",
                captureReason: "",
                typed: false,
                components: [],
                usedAt: "",
                halfTime: false,
                whichTime: "",
                // It can be from a look at the receipt meanwhile.
                lastError: null,
                lastErrorRetry: null,
            });
            if (savedHere(res)) {
                // It can be on the server too, if only its answer was lost.
                useSeq += 1;
                state.useRead = "unknown";
                render();
                return;
            }
            const replaced = state.replacing;
            if (replaced)
                setReplacing(false);
            if (usesRead !== readBefore || state.useRead === "asking") {
                // Somebody may have recorded another one since the server answered this.
                state.notice = `Your entry is saved (receipt ${res.receipt.event_id}).`;
                await readAfterSaving();
                return;
            }
            useSeq += 1;
            state.recordedUse = res.use;
            state.useRead = "answered";
            state.savedUnseen = false;
            state.notice = replaced
                ? "The new dialyzer is recorded."
                : `Saved use ${res.use.use_id} (receipt ${res.receipt.event_id}).`;
            render();
        }
        catch (err) {
            if (disposed || mySeq !== seq)
                return;
            state.busy = false;
            const formatted = formatStockError(err);
            if (REFUSED_FOR_GOOD.has(formatted.code) ||
                REFUSED_FOR_NOW.has(formatted.code)) {
                const n = formatted.fields
                    .map((field) => /^kit\.components\.(\d+)$/.exec(field)?.[1])
                    .find(Boolean);
                const lot = n && state.components[Number(n)]?.lot_id;
                if (lot ||
                    formatted.fields.includes("serial") ||
                    !formatted.fields.length)
                    state.refused.push({
                        what: lot ? `lot/${lot}` : serialKey(),
                        code: formatted.code,
                        usedAt: state.usedAt,
                    });
            }
            state.lastError = formatted.message;
            state.lastErrorRetry = formatted.retryable;
            state.lastErrorHardStop = formatted.hardStop;
            state.lotRefused =
                (formatted.code?.startsWith("lot_") ?? false) &&
                    !formatted.fields.includes("serial");
            // A repeat may be refused before its turn. That says nothing about the first.
            if (sessionEnded(err) || (retry && !judged(err)))
                state.lastErrorRetry = "same_key";
            if (state.lastErrorRetry !== "same_key")
                clearPending();
            if (formatted.code === "dialyzer_changed") {
                // The reason was given for the other one. The lots stay.
                dropSerial();
                state.replacing = false;
                state.replaceReason = "";
                state.replaces = null;
            }
            if (judged(err)) {
                // Somebody else may have recorded another one since. The message stays, whatever the
                // read says.
                state.recordedUse = null;
                state.useRead = "asking";
                render();
                await loadRecordedUse();
                return;
            }
            render();
        }
    }
    /** Whether what was sent from here is the use on record. Null if nobody knows. */
    async function isOnRecord() {
        const lines = new Set(state.components.map(({ line_id }) => line_id));
        try {
            const use = await operations.readUse({ session_id: state.sessionId });
            return use.components.some(({ line_id }) => lines.has(line_id));
        }
        catch (err) {
            return formatStockError(err).code === "use_not_recorded" ? false : null;
        }
    }
    async function checkReceipt() {
        const key = state.pendingKey;
        if (disposed || state.busy || !key)
            return;
        try {
            const receipt = await operations.readReceipt({ key });
            if (disposed || state.pendingKey !== key)
                return;
            // The server keeps a receipt for an entry of this tablet that did not count, too.
            const counted = state.replacing || (await isOnRecord());
            if (disposed || state.pendingKey !== key)
                return;
            if (counted === null) {
                state.lastError =
                    "The server has an answer to this recording, but it is not known yet whether it counted. Check it again, or send it again. The same recording never counts twice.";
                return render();
            }
            if (!counted) {
                seq += 1;
                state.busy = false;
                clearPending();
                state.lastError =
                    "The server looked at this recording and did not count it, so its supplies are not deducted. Compare what is on record below. The list of entries on this tablet can say why.";
                state.lastErrorRetry = "never";
                lookForUse();
                return;
            }
            // It settles a repeat too, whose own answer can be older than what is read now.
            seq += 1;
            state.busy = false;
            // What is on record now is no longer what this screen showed before.
            setReplacing(false);
            state.notice = `Command already saved (receipt ${receipt.event_id}).`;
            await readAfterSaving();
        }
        catch (err) {
            if (disposed || state.pendingKey !== key)
                return;
            if (err?.status === 404) {
                // It can still be on its way into the record. Only a repeat gets an answer.
                state.lastError =
                    "The server does not have it yet, and may still be working on it. Send it again. The same recording never counts twice.";
            }
            else
                state.lastError = `Receipt lookup failed: ${formatStockError(err).message}`;
            render();
        }
    }
    function buildCaptureCard() {
        const card = el("section", "dc-scan-card");
        card.appendChild(el("h2", undefined, state.replacing ? "New dialyzer" : "Dialyzer and kit used"));
        if (state.lastError) {
            const cls = state.lastErrorHardStop
                ? "dc-scan-banner dc-scan-banner-err"
                : "dc-scan-banner dc-scan-banner-warn";
            const box = el("div", cls, state.lastError);
            box.setAttribute("role", "alert");
            box.setAttribute("data-scan-error", state.lastErrorHardStop ? "hard-stop" : "error");
            card.appendChild(box);
        }
        for (const [name, text] of [
            ["kits-unread", state.kitsUnread],
            ["kit-problem", state.kitProblem],
        ]) {
            if (!text)
                continue;
            const box = el("div", "dc-scan-banner dc-scan-banner-warn", text);
            box.setAttribute("role", "alert");
            box.setAttribute(`data-scan-${name}`, "true");
            card.appendChild(box);
        }
        if (copyAsked &&
            kitsOld() &&
            !state.pendingKey &&
            !waitsHere() &&
            state.components.length > 0) {
            const ask = el("div", "dc-scan-banner dc-scan-banner-warn");
            ask.setAttribute("role", "alert");
            ask.setAttribute("data-scan-copied-kit", "true");
            ask.appendChild(el("p", undefined, "The kits could not be read from the server just now, and a newer one can plan other amounts. Compare each amount with what was opened. If one is wrong, remove it and add it again."));
            const list = el("ul");
            for (const one of state.components)
                list.appendChild(el("li", undefined, `${one.item_code}, lot ${one.lot_code}: ${one.quantity}`));
            ask.appendChild(list);
            const right = el("button", "dc-scan-btn", "These amounts were opened. Record it");
            right.type = "button";
            right.setAttribute("data-scan-copied-right", "true");
            right.addEventListener("click", () => void submitUse(true), { signal });
            ask.appendChild(right);
            card.appendChild(ask);
        }
        if (waitsHere()) {
            const kept = el("div", "dc-scan-banner dc-scan-banner-warn", "Saved on this tablet. Whether the server has it already is not known until it was sent. Do not enter it again. Another tablet may have used the same dialyzer, so the server decides when it arrives.");
            kept.setAttribute("role", "status");
            kept.setAttribute("data-scan-saved-here", "true");
            card.appendChild(kept);
        }
        if (state.notice) {
            const ok = el("div", "dc-scan-banner dc-scan-banner-ok", state.notice);
            ok.setAttribute("data-scan-notice", "true");
            card.appendChild(ok);
        }
        // Dialyzer serial lookup
        const serialField = el("div", "dc-scan-field");
        serialField.appendChild(el("label", undefined, "Scan dialyzer serial (press Enter)"));
        const sRow = el("div", "dc-scan-row");
        const sInput = el("input");
        sInput.type = "text";
        sInput.value = state.serialQuery;
        sInput.setAttribute("data-scan-serial-input", "true");
        sInput.addEventListener("input", (event) => {
            state.serialQuery = sInput.value;
            // As long as something of the photo's code is left, somebody corrects it.
            const { inputType } = event;
            const left = inputType?.startsWith("delete") ? 0 : 1;
            if (photo && sInput.value.length <= left) {
                photo = false;
                state.captureReason = "";
            }
            typing.changed(sInput.value, inputType);
            // Another code is on its way, so the last dialyzer is no longer meant.
            if (state.serial && sInput.value.trim()) {
                dropSerial();
                render();
            }
        }, { signal });
        sInput.addEventListener("keydown", (ev) => {
            if (ev.timeStamp)
                typing.pressed(ev.timeStamp);
            if (ev.key === "Enter") {
                ev.preventDefault();
                void lookupSerial(sInput.value);
            }
        }, { signal });
        sRow.appendChild(sInput);
        const sBtn = el("button", "dc-scan-btn", "Lookup serial");
        sBtn.type = "button";
        sBtn.addEventListener("click", () => void lookupSerial(sInput.value), {
            signal,
        });
        sRow.appendChild(sBtn);
        serialField.appendChild(sRow);
        card.appendChild(serialField);
        if (state.serial) {
            const s = state.serial;
            const stop = serialHardStopReason(s);
            const info = el("div", 
            // Never green: only the server knows whether it fits this patient today.
            stop ? "dc-scan-banner dc-scan-banner-err" : "dc-scan-banner");
            info.setAttribute("data-scan-serial-view", s.serial);
            info.appendChild(el("div", undefined, state.serialFrom === "copy"
                ? `${s.serial} · Owner: ${s.owner} · From the copy on this tablet. It can have been used since, so check its label.`
                : state.serialFrom === "before"
                    ? `${s.serial} · Owner: ${s.owner} · Looked up before it was sent. Look it up again to see its present state.`
                    : `${s.serial} · Owner: ${s.owner} · State: ${s.state} · Uses: ${s.uses}/${s.max_uses} · v${s.version}`));
            const today = localDate(new Date(nowIso()));
            info.appendChild(el("strong", undefined, stop ?? labelNote(s, today)));
            card.appendChild(info);
            if (s.owner === "BYO") {
                const byo = el("div", "dc-scan-banner");
                byo.setAttribute("data-scan-byo-section", "true");
                byo.appendChild(el("h3", undefined, "BYO Visual Verification (all 3 required)"));
                const mk = (attr, label, checked, onChange) => {
                    const l = el("label");
                    l.style.display = "block";
                    const cb = el("input");
                    cb.type = "checkbox";
                    cb.checked = checked;
                    cb.setAttribute(attr, "true");
                    cb.addEventListener("change", () => {
                        onChange(cb.checked);
                        clearPending();
                        render();
                    }, { signal });
                    l.appendChild(cb);
                    l.appendChild(doc.createTextNode(` ${label}`));
                    byo.appendChild(l);
                };
                mk("data-byo-serial-matches", "Serial matches patient unit", state.byoSerialMatches, (v) => (state.byoSerialMatches = v));
                mk("data-byo-model-matches", "Model matches prescription", state.byoModelMatches, (v) => (state.byoModelMatches = v));
                mk("data-byo-not-expired", "Unit is not expired", state.byoNotExpired, (v) => (state.byoNotExpired = v));
                card.appendChild(byo);
            }
        }
        if (state.replacing) {
            const why = el("input");
            why.type = "text";
            why.placeholder = "Why it is replaced (e.g. clotted)";
            why.value = state.replaceReason;
            why.setAttribute("data-scan-replace-reason", "true");
            why.setAttribute("aria-label", "Why the dialyzer is replaced");
            why.addEventListener("input", () => {
                state.replaceReason = why.value;
                clearPending();
            }, { signal });
            card.appendChild(why);
        }
        // Capture mode (barcode vs manual with required reason code)
        const capRow = el("div", "dc-scan-row");
        const capLabel = el("label", undefined, "Capture: ");
        const capSelect = el("select");
        capSelect.setAttribute("data-scan-capture-mode", "true");
        for (const [val, text] of [
            ["barcode", "Barcode scanner"],
            ["manual", "Manual (not counted as barcode)"],
        ]) {
            const opt = el("option", undefined, text);
            opt.value = val;
            if (val === state.capture)
                opt.selected = true;
            // A typed code can never count as a scan.
            if (val === "barcode" && state.typed)
                opt.disabled = true;
            capSelect.appendChild(opt);
        }
        capSelect.addEventListener("change", () => {
            state.capture = capSelect.value;
            clearPending();
            render();
        }, { signal });
        capLabel.appendChild(capSelect);
        capRow.appendChild(capLabel);
        if (state.typed) {
            const note = el("span", undefined, "This code was typed, not scanned. Say why.");
            note.setAttribute("data-scan-typed", "true");
            capRow.appendChild(note);
        }
        if (state.capture === "manual") {
            const rInput = el("input");
            rInput.type = "text";
            rInput.placeholder = "Reason code (e.g. torn_label)";
            rInput.value = state.captureReason;
            rInput.setAttribute("data-scan-capture-reason", "true");
            rInput.addEventListener("input", () => {
                state.captureReason = rInput.value;
                clearPending();
            }, { signal });
            capRow.appendChild(rInput);
        }
        card.appendChild(capRow);
        // Kit recipe selection
        const recipeField = el("div", "dc-scan-field");
        recipeField.style.marginTop = "10px";
        recipeField.appendChild(el("label", undefined, "Kit recipe"));
        const rSelect = el("select");
        rSelect.setAttribute("data-scan-recipe-select", "true");
        if (state.kits.length > 0 && !selectedRecipe()) {
            const none = el("option", undefined, "Choose the kit");
            none.value = "";
            none.selected = true;
            rSelect.appendChild(none);
            rSelect.value = "";
        }
        for (const kit of state.kits) {
            const opt = el("option", undefined, `${kit.code} (rev ${kit.revision})`);
            opt.value = kit.recipe_id;
            if (kit.recipe_id === state.selectedRecipeId)
                opt.selected = true;
            rSelect.appendChild(opt);
        }
        rSelect.addEventListener("change", () => {
            state.selectedRecipeId = rSelect.value || null;
            // Quantities and substitutions were meant for the other kit.
            chooseLot(state.selectedLotId);
            state.substitutedFor = "";
            state.substitutionReason = "";
            const dropped = state.components.length > 0;
            state.leftover.push(...state.components);
            state.components = [];
            kitChanged();
            if (dropped && !state.lastErrorHardStop)
                state.lastError = "This is another kit. Add the lots again.";
            render();
        }, { signal });
        recipeField.appendChild(rSelect);
        card.appendChild(recipeField);
        // Lot lookup & disambiguation
        const lotSec = el("div", "dc-scan-banner");
        lotSec.appendChild(el("h3", undefined, "Actual Kit Lot Lookup"));
        const lotRow = el("div", "dc-scan-row");
        const lotInput = el("input");
        lotInput.type = "text";
        lotInput.placeholder = "Scan lot code";
        lotInput.value = state.lotQuery;
        lotInput.setAttribute("data-scan-lot-input", "true");
        lotInput.addEventListener("input", () => (state.lotQuery = lotInput.value), {
            signal,
        });
        lotInput.addEventListener("keydown", (ev) => {
            if (ev.key === "Enter") {
                ev.preventDefault();
                void lookupLot(lotInput.value);
            }
        }, { signal });
        lotRow.appendChild(lotInput);
        const lBtn = el("button", "dc-scan-btn", "Find lot");
        lBtn.type = "button";
        lBtn.addEventListener("click", () => void lookupLot(lotInput.value), {
            signal,
        });
        lotRow.appendChild(lBtn);
        lotSec.appendChild(lotRow);
        if (state.lotsNext.length > 0) {
            const next = el("div", undefined, `Scanned already, and next: ${state.lotsNext.join(", ")}`);
            next.setAttribute("role", "status");
            next.setAttribute("data-scan-lots-next", "true");
            lotSec.appendChild(next);
        }
        if (state.lotMatches.length > 0) {
            const matchRow = el("div", "dc-scan-row");
            matchRow.style.marginTop = "8px";
            const mSelect = el("select");
            mSelect.setAttribute("data-scan-lot-match", "true");
            if (!state.selectedLotId) {
                if (state.lotMatches.length === 1)
                    lotSec.appendChild(el("p", undefined, "This comes from the copy on this tablet, which may not know every lot. Compare the item with the pack. If it is another one, leave it out and use paper."));
                const none = el("option", undefined, "Choose the item");
                none.value = "";
                none.selected = true;
                mSelect.appendChild(none);
            }
            for (const m of state.lotMatches) {
                const opt = el("option", undefined, `${m.item_code} · ${m.lot_code} (${m.base_unit})`);
                opt.value = m.lot_id;
                if (m.lot_id === state.selectedLotId)
                    opt.selected = true;
                mSelect.appendChild(opt);
            }
            mSelect.addEventListener("change", () => {
                chooseLot(mSelect.value || null);
                render();
            }, { signal });
            matchRow.appendChild(mSelect);
            const qInput = el("input");
            qInput.type = "text";
            qInput.value = state.componentQty;
            qInput.setAttribute("data-scan-component-qty", "true");
            qInput.addEventListener("input", () => (state.componentQty = qInput.value), {
                signal,
            });
            matchRow.appendChild(qInput);
            const chosen = selectedLot();
            if (chosen && needsSubstitution(chosen)) {
                const forLabel = el("label", undefined, "Used instead of: ");
                const forSelect = el("select");
                forSelect.setAttribute("data-scan-substituted-for", "true");
                const none = el("option", undefined, "Choose the planned item");
                none.value = "";
                none.selected = !state.substitutedFor;
                forSelect.appendChild(none);
                for (const planned of selectedRecipe()?.components ?? []) {
                    const opt = el("option", undefined, planned.item_code);
                    opt.value = planned.item_id;
                    opt.selected = planned.item_id === state.substitutedFor;
                    forSelect.appendChild(opt);
                }
                forSelect.addEventListener("change", () => {
                    state.substitutedFor = forSelect.value;
                }, { signal });
                forLabel.appendChild(forSelect);
                matchRow.appendChild(forLabel);
                const why = el("input");
                why.type = "text";
                why.placeholder = "Reason (e.g. out_of_stock)";
                why.value = state.substitutionReason;
                why.setAttribute("data-scan-substitution-reason", "true");
                why.setAttribute("aria-label", "Reason for the substitution");
                why.addEventListener("input", () => {
                    state.substitutionReason = why.value;
                }, { signal });
                matchRow.appendChild(why);
            }
            const addBtn = el("button", "dc-scan-btn", "Add component");
            addBtn.type = "button";
            addBtn.disabled = !chosen;
            addBtn.setAttribute("data-scan-add-component", "true");
            addBtn.addEventListener("click", addSelectedLot, { signal });
            matchRow.appendChild(addBtn);
            lotSec.appendChild(matchRow);
        }
        if (state.components.length > 0) {
            const ul = el("ul", "dc-scan-list");
            for (const c of state.components) {
                const planned = state.kits
                    .flatMap((kit) => kit.components)
                    .find((item) => item.item_id === c.substituted_for);
                const li = el("li", "dc-scan-item", `${c.item_code} · lot ${c.lot_code} · qty ${c.quantity}${c.substituted_for ? ` · instead of ${planned?.item_code ?? "a planned item"} (${c.substitution_reason})` : ""} `);
                const remove = el("button", "dc-scan-btn", "Remove");
                remove.type = "button";
                remove.setAttribute("data-scan-remove-component", "true");
                remove.setAttribute("aria-label", `Remove ${c.item_code} lot ${c.lot_code}`);
                remove.addEventListener("click", () => {
                    state.components = state.components.filter((other) => other !== c);
                    kitChanged();
                    render();
                }, { signal });
                li.appendChild(remove);
                ul.appendChild(li);
            }
            lotSec.appendChild(ul);
        }
        if (state.leftover.length > 0) {
            const box = el("div");
            box.setAttribute("role", "status");
            box.setAttribute("data-scan-leftover", "true");
            box.appendChild(el("div", undefined, "These were added before. Add each one again, or say that it was not used."));
            const ul = el("ul", "dc-scan-list");
            for (const c of state.leftover) {
                const li = el("li", "dc-scan-item", `${c.item_code} · lot ${c.lot_code} · qty ${c.quantity} `);
                const out = el("button", "dc-scan-btn", "Not used");
                out.type = "button";
                const again = el("button", "dc-scan-btn", "Add it again");
                again.type = "button";
                again.setAttribute("data-scan-leftover-again", "true");
                again.setAttribute("aria-label", `Add ${c.item_code} lot ${c.lot_code} again`);
                again.addEventListener("click", () => addAgain(c), { signal });
                li.appendChild(again);
                out.setAttribute("data-scan-leftover-out", "true");
                out.setAttribute("aria-label", `${c.item_code} lot ${c.lot_code} was not used`);
                out.addEventListener("click", () => {
                    state.leftover = state.leftover.filter((other) => other !== c);
                    kitChanged();
                    render();
                }, { signal });
                li.appendChild(out);
                ul.appendChild(li);
            }
            box.appendChild(ul);
            lotSec.appendChild(box);
        }
        card.appendChild(lotSec);
        const atField = el("div", "dc-scan-field");
        const atLabel = el("label", undefined, hasEnded()
            ? "When this dialyzer was used: "
            : "When it was used, if not now: ");
        const at = el("input");
        at.type = "datetime-local";
        at.value = state.usedAt;
        at.setAttribute("data-scan-used-at", "true");
        at.addEventListener("input", () => {
            state.usedAt = at.value;
            state.whichTime = "";
            state.halfTime = at.validity?.badInput === true;
            clearPending();
        }, { signal });
        atLabel.appendChild(at);
        atField.appendChild(atLabel);
        const zone = el("span");
        const showZone = () => {
            zone.textContent = `This tablet reads it as ${typedZone(at.value)}. If the clock at the centre shows another time, correct the tablet first.`;
        };
        showZone();
        at.addEventListener("input", showZone, { signal });
        zone.setAttribute("data-scan-zone", "true");
        atField.appendChild(zone);
        const moments = state.usedAt ? momentsOf(state.usedAt) : [];
        if (moments.length > 1) {
            const which = el("select");
            which.setAttribute("data-scan-which-time", "true");
            which.setAttribute("aria-label", "Which of the two times");
            const none = el("option", undefined, "Choose which one it was");
            none.value = "";
            which.appendChild(none);
            moments.forEach((one, n) => {
                const opt = el("option", undefined, `${n ? "After" : "Before"} the clocks went back (${tabletZone(one)})`);
                opt.value = one.toISOString();
                opt.selected = opt.value === state.whichTime;
                which.appendChild(opt);
            });
            which.addEventListener("change", () => (state.whichTime = which.value), {
                signal,
            });
            atField.appendChild(which);
        }
        card.appendChild(atField);
        // Submit / Retry / Receipt check
        const submitRow = el("div", "dc-scan-row");
        const canRetry = !state.lastErrorHardStop &&
            state.lastErrorRetry !== "never" &&
            state.pendingKey !== null;
        const submitBtn = el("button", "dc-scan-btn dc-scan-btn-primary", state.busy
            ? "Submitting…"
            : canRetry
                ? "Retry submit (same key)"
                : state.replacing
                    ? "Record the new dialyzer"
                    : "Record accepted use");
        submitBtn.type = "button";
        submitBtn.setAttribute("data-scan-submit", "true");
        submitBtn.disabled =
            state.busy ||
                state.savedUnseen ||
                (state.recordedUse !== null && !state.replacing && !unsettled()) ||
                waitsHere() ||
                (state.components.length === 0 && !state.replacing) ||
                !state.serial ||
                (!selectedRecipe() && !unsettled()) ||
                Boolean(state.serial && serialHardStopReason(state.serial)) ||
                (state.lastErrorHardStop && state.lastErrorRetry === "never");
        submitBtn.addEventListener("click", () => void submitUse(), { signal });
        submitRow.appendChild(submitBtn);
        if (canRetry) {
            const checkBtn = el("button", "dc-scan-btn", "Check saved receipt");
            checkBtn.type = "button";
            checkBtn.setAttribute("data-scan-check-receipt", "true");
            checkBtn.addEventListener("click", () => void checkReceipt(), { signal });
            submitRow.appendChild(checkBtn);
        }
        if (state.lotCode && state.lotMatches.length === 0) {
            const again = el("button", "dc-scan-btn", "Look this lot up again");
            again.type = "button";
            again.disabled = state.busy;
            again.setAttribute("data-scan-lot-again", "true");
            again.addEventListener("click", () => void lookupLot(state.lotCode, true), { signal });
            submitRow.appendChild(again);
        }
        if (state.kitProblem || state.lotCode || state.lotsNext.length > 0) {
            const leave = el("button", "dc-scan-btn", state.lotCode ? `Leave lot ${state.lotCode} out` : "Leave this lot out");
            leave.type = "button";
            leave.disabled = state.busy;
            leave.setAttribute("data-scan-leave-out", "true");
            leave.addEventListener("click", () => {
                leaveOut();
                render();
                focusSelector('[data-scan-lot-input="true"]');
                nextLot();
            }, { signal });
            submitRow.appendChild(leave);
        }
        if (state.components.length === 0 && !state.recordedUse)
            submitRow.appendChild(el("span", undefined, "Add the kit lots you used to record this."));
        if (state.replacing) {
            submitRow.appendChild(el("span", undefined, "Add only lots that you opened in addition."));
            const stop = el("button", "dc-scan-btn", "Do not replace it");
            stop.type = "button";
            stop.setAttribute("data-scan-keep", "true");
            stop.addEventListener("click", stopReplacing, { signal });
            submitRow.appendChild(stop);
        }
        card.appendChild(submitRow);
        return card;
    }
    function buildReceiptCard() {
        const card = el("section", "dc-scan-card");
        card.setAttribute("data-scan-receipts", "true");
        card.appendChild(el("h2", undefined, "Recorded Use"));
        // Sent, and maybe saved. What was on record before says nothing now.
        if (state.pendingKey &&
            (state.busy || unsettled()) &&
            (state.replacing || !state.recordedUse)) {
            card.appendChild(el("p", "dc-scan-banner dc-scan-banner-warn", state.replacing
                ? "The replacement has no answer yet. Until then it is not known which dialyzer is on record."
                : "This recording has no answer yet. Until then it is not known whether it is on record."));
            return card;
        }
        if (!state.recordedUse && waitsHere()) {
            card.appendChild(el("p", "dc-scan-banner dc-scan-banner-warn", "This recording waits on this tablet. Whether the server has it already is not known until it was sent."));
            return card;
        }
        if (!state.recordedUse && state.useRead !== "answered") {
            const unknown = state.useRead === "unknown";
            card.appendChild(el("p", unknown ? "dc-scan-banner dc-scan-banner-warn" : undefined, unknown && state.savedUnseen
                ? "Your entry is saved, but cannot be shown now. Look again before you go on."
                : unknown
                    ? "Whether a dialyzer is already recorded for this session is not known now. Check before you record one, or ask the person who was here before."
                    : "Looking for a recorded dialyzer…"));
            if (unknown) {
                const again = el("button", "dc-scan-btn", "Check again");
                again.type = "button";
                again.setAttribute("data-scan-read-use", "true");
                again.addEventListener("click", () => {
                    if (state.useRead === "unknown")
                        lookForUse();
                }, { signal });
                card.appendChild(again);
            }
            return card;
        }
        if (!state.recordedUse) {
            card.appendChild(el("p", undefined, "No accepted use recorded yet. The server decides ownership, eligibility, and stock movements."));
            return card;
        }
        const u = state.recordedUse;
        const ok = el("div", "dc-scan-banner dc-scan-banner-ok");
        ok.setAttribute("data-recorded-use-id", u.use_id);
        ok.appendChild(el("div", undefined, `${u.serial} · ${u.ownership} · Use ${u.use_no}/${u.max_uses} · Capture: ${u.capture} · Verification: ${u.verification}`));
        card.appendChild(ok);
        const ul = el("ul", "dc-scan-list");
        for (const m of u.movements) {
            ul.appendChild(el("li", "dc-scan-item", `Stock: ${m.kind} · ${lotName(u, m.lot_id)} · qty ${m.quantity}`));
        }
        card.appendChild(ul);
        for (const next of u.replacements ?? []) {
            const row = el("div", "dc-scan-banner dc-scan-banner-ok", `Replaced by ${next.serial} · ${next.ownership} · Use ${next.use_no}/${next.max_uses} · Capture: ${next.capture} · Why: ${next.reason}`);
            row.setAttribute("data-scan-replacement", next.serial);
            card.appendChild(row);
        }
        if (operations.replaceDialyzer && !state.replacing) {
            const swap = el("button", "dc-scan-btn", "Replace the dialyzer");
            swap.type = "button";
            swap.setAttribute("data-scan-replace", "true");
            swap.addEventListener("click", () => setReplacing(true), { signal });
            card.appendChild(swap);
        }
        return card;
    }
    function render() {
        if (disposed)
            return;
        noteHalfTime();
        kitGone();
        const style = el("style", undefined, SCAN_STYLES);
        const shell = el("div", "dc-scan");
        const grid = el("div", "dc-scan-grid");
        grid.appendChild(buildCaptureCard());
        grid.appendChild(buildReceiptCard());
        shell.appendChild(grid);
        // What is being recorded must stay as sent until the answer is known.
        if (state.busy || unsettled()) {
            const usable = lookingUp()
                ? ["data-scan-lot-input"]
                : state.busy
                    ? []
                    : ["data-scan-submit", "data-scan-check-receipt"];
            for (const tag of ["input", "select", "button"])
                for (const node of Array.from(shell.querySelectorAll(tag)))
                    if (!usable.some((name) => node.getAttribute(name) !== null))
                        node.disabled = true;
        }
        focusKept(() => root.replaceChildren(style, shell));
        // Nothing else takes what a scanner types until the answer is here.
        if (lookingUp())
            focusSelector('[data-scan-lot-input="true"]');
    }
    render();
    void loadInitialKits();
    void loadRecordedUse();
    return () => {
        if (disposed)
            return;
        noteHalfTime();
        unwatch?.();
        // If it is kept on this tablet as well, a repeat with its key counts once.
        if (state.pendingKey && (state.busy || unsettled()))
            unanswered?.set(state.sessionId, {
                ...state,
                busy: false,
                lastError: state.lastError ?? "No answer came. Send it again.",
                lastErrorRetry: "same_key",
            });
        else if ((lotsOpen() ||
            state.usedAt ||
            state.halfTime ||
            state.refused.length > 0) &&
            !state.pendingKey)
            unanswered?.set(state.sessionId, {
                ...state,
                busy: false,
                pendingKey: null,
                pendingOccurredAt: null,
                kitProblem: state.kitProblem ??
                    (state.lotCode && !state.lotMatches.length
                        ? `The lot ${state.lotCode} was not looked up.`
                        : null),
            });
        else
            unanswered?.delete(state.sessionId);
        disposed = true;
        seq += 1;
        controller.abort();
        root.replaceChildren();
    };
}
