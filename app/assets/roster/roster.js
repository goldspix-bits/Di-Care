import { sayCheck } from "../reuse/problems.js";
import { elapsed } from "../shell/elapsed.js";
import { byName, named } from "../shell/names.js";
import { fromCode, refusal } from "../shell/words.js";
import { formatApiFailure, isLoopReleased, normalizeReasonCode, } from "./contract.js";
import { keepFocus } from "../shell/focus.js";
import { newKey } from "../shell/keys.js";
import { judged, sessionEnded } from "../shell/unanswered.js";
export function localDate(at) {
    const part = (value) => String(value).padStart(2, "0");
    return `${at.getFullYear()}-${part(at.getMonth() + 1)}-${part(at.getDate())}`;
}
export function groupRejectedLines(rejected) {
    const byLine = new Map();
    for (const err of rejected) {
        const existing = byLine.get(err.line);
        if (existing)
            existing.push(err);
        else
            byLine.set(err.line, [err]);
    }
    return Array.from(byLine.entries())
        .sort((a, b) => a[0] - b[0])
        .map(([line, errors]) => ({ line, errors }));
}
const STATE_LABELS = {
    draft: "Draft",
    started: "Started",
    completed: "Completed",
    shortened: "Shortened",
    cancelled: "Cancelled",
    missed: "Missed",
};
const READINESS_LABELS = {
    released: "Released — ready",
    held: "Held — start disabled",
    stale: "Stale — start disabled",
    unknown: "Unknown — start disabled",
};
const ROSTER_STYLES = `
.dc-roster {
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
  --dc-info-bg: #e8f0fe;
  --dc-info-fg: #174ea6;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  color: var(--dc-text);
  background: var(--dc-bg);
  padding: 16px;
  box-sizing: border-box;
}
.dc-roster *, .dc-roster *::before, .dc-roster *::after {
  box-sizing: border-box;
}
.dc-roster-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  max-width: 1360px;
  margin: 0 auto;
}
@media (min-width: 1024px) {
  .dc-roster-grid {
    grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
    align-items: start;
  }
}
.dc-card {
  background: var(--dc-surface);
  border: 1px solid var(--dc-border);
  border-radius: 10px;
  padding: 16px;
}
.dc-card h2, .dc-card h3 {
  margin: 0 0 12px 0;
  font-size: 1rem;
  font-weight: 650;
}
.dc-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.dc-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(105px, 1fr));
  gap: 8px;
  margin: 12px 0;
}
.dc-stat {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: #fafbfc;
}
.dc-stat-label { display: block; font-size: 0.75rem; color: var(--dc-muted); }
.dc-stat-value { display: block; font-size: 1.15rem; font-weight: 700; }
.dc-badge {
  flex: none;
  white-space: nowrap;
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
}
.dc-badge-released, .dc-badge-started { background: var(--dc-ok-bg); color: var(--dc-ok-fg); }
.dc-badge-unknown, .dc-badge-draft { background: #eceff1; color: #37474f; }
.dc-badge-stale, .dc-badge-shortened { background: var(--dc-warn-bg); color: var(--dc-warn-fg); }
.dc-badge-held, .dc-badge-cancelled, .dc-badge-missed { background: var(--dc-err-bg); color: var(--dc-err-fg); }
.dc-badge-completed { background: var(--dc-info-bg); color: var(--dc-info-fg); }
.dc-banner {
  border-radius: 8px;
  padding: 10px 12px;
  margin: 10px 0;
  font-size: 0.9rem;
}
.dc-banner-error { background: var(--dc-err-bg); color: var(--dc-err-fg); border: 1px solid #f5c2c7; }
.dc-banner-info { background: var(--dc-info-bg); color: var(--dc-info-fg); border: 1px solid #c6dafc; }
.dc-banner-ok { background: var(--dc-ok-bg); color: var(--dc-ok-fg); border: 1px solid #b7dfbf; }
.dc-banner-warn { background: var(--dc-warn-bg); color: var(--dc-warn-fg); border: 1px solid #f3d78a; }
.dc-btn {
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
.dc-btn-primary {
  background: var(--dc-accent);
  border-color: var(--dc-accent);
  color: #ffffff;
}
.dc-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.dc-btn:focus-visible, .dc-list-item:focus-visible, select:focus-visible, input:focus-visible {
  outline: 3px solid #1a73e8;
  outline-offset: 2px;
}
.dc-list {
  list-style: none;
  padding: 0;
  margin: 8px 0 0 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.dc-list-item {
  width: 100%;
  text-align: left;
  border: 1px solid var(--dc-border);
  background: var(--dc-surface);
  color: var(--dc-text);
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
}
.dc-list-item[aria-selected="true"] {
  border-color: var(--dc-accent);
  background: #f0f6fc;
}
.dc-divider { border: 0; border-top: 1px solid var(--dc-border); margin: 16px 0; }
.dc-kv {
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr);
  gap: 6px 12px;
  font-size: 0.9rem;
  margin: 10px 0;
}
.dc-kv dt { color: var(--dc-muted); }
.dc-kv dd { margin: 0; font-weight: 500; overflow-wrap: anywhere; word-break: break-all; }
.dc-roster input[type="text"], .dc-roster input[type="date"], .dc-roster select {
  border: 1px solid var(--dc-border);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 0.9rem;
  background: #ffffff;
  color: var(--dc-text);
}
`;
// What a refused start says about the loop, until the stations are read again.
const REFUSED_LOOP = {
    release_held: "held",
    release_stale: "stale",
    release_unknown: "unknown",
};
const RETRY = {
    start: "data-roster-start",
    finish: "data-roster-end-session",
    undelivered: "data-roster-undelivered-submit",
};
const LOOK_EVERY = 20_000;
// Longer than this, no answer about the water holds.
const STATIONS_LAST = 60_000;
const emptyCard = () => ({
    confirmedAt: null,
    finishOutcome: "completed",
    finishReason: "",
    undeliveredOutcome: "cancelled",
    undeliveredReason: "",
    opened: [],
    pendingCommand: null,
    actionError: null,
});
// No station has this ID. The chosen one is gone, so nothing is chosen.
const GONE = "gone";
export function mountRoster(root, operations) {
    const doc = root.ownerDocument;
    const controller = new AbortController();
    const { signal } = controller;
    const focusKept = keepFocus(root);
    const nextKey = operations.createIdempotencyKey ?? newKey;
    const nowIso = operations.now ?? (() => new Date().toISOString());
    let disposed = false;
    let previewSeq = 0;
    let loadSeq = 0;
    let actionSeq = 0;
    let stationSeq = 0;
    // Looks up to this one say nothing new, because a later one or a command did.
    let stationsKnown = 0;
    // How old the last answer about the stations is.
    let stationsAge = () => Infinity;
    // A look is on its way, and its answer still counts.
    let looking = false;
    let waiting;
    let ending;
    // The day on screen came from the clock of this device.
    let guessed = false;
    // Finds a wrong dialyzer before the start. It records no use and blocks nothing.
    let checked = null;
    // Half a serial, which survives when the card is drawn again.
    let typedDialyzer = "";
    let checking = 0;
    const unanswered = operations.unanswered ?? new Map();
    const openedSupplies = operations.openedSupplies ?? new Map();
    const unansweredFile = operations.unansweredFile ?? new Map();
    // Empty until the server has said which day it is at the centre.
    const initialDate = operations.initialServiceDate ?? "";
    const state = {
        serviceDate: initialDate,
        lastGoodImport: operations.initialLastImport ?? null,
        preview: null,
        previewCsv: null,
        previewDate: null,
        previewFileName: null,
        previewError: null,
        counts: {},
        sessions: [],
        stations: [],
        selectedSessionId: operations.initialSessionId ?? null,
        selectedStationId: null,
        ...emptyCard(),
        openedKind: "serial",
        openedCode: "",
        openedQty: "1",
        openedAsk: null,
        openedNext: [],
        openedMatches: [],
        pendingCommit: null,
        importError: null,
        importNotice: null,
        loadError: null,
        stationsAsking: false,
        stationsUnread: false,
        actionNotice: null,
        busyPreview: false,
        busyCommit: false,
        busyLoad: false,
        busyAction: false,
    };
    function el(tag, className, text) {
        const node = doc.createElement(tag);
        if (className)
            node.className = className;
        if (text !== undefined)
            node.textContent = text;
        return node;
    }
    function selectedSession() {
        if (!state.selectedSessionId)
            return null;
        return (state.sessions.find((s) => s.session_id === state.selectedSessionId) ??
            null);
    }
    /** The server said how long a release holds without anything new. */
    function readinessOf(station) {
        const holds = Math.min(STATIONS_LAST, (station.ready_for_seconds ?? Infinity) * 1000);
        return station.readiness === "released" && stationsAge() > holds
            ? "unknown"
            : station.readiness;
    }
    /** Draws again when the next release ends, also if every look hangs. */
    function watchEnds() {
        clearTimeout(ending);
        const left = state.stations
            .filter((one) => one.ready_for_seconds != null)
            .map((one) => Math.min(STATIONS_LAST, one.ready_for_seconds * 1000) -
            stationsAge())
            .filter((ms) => ms >= 0);
        if (left.length === 0)
            return;
        ending = setTimeout(() => {
            render();
            watchEnds();
        }, Math.min(...left) + 50);
    }
    /** Its water is released, and the station itself has no known fault. */
    function isReady(station) {
        return (isLoopReleased(readinessOf(station)) &&
            !station.out_of_service &&
            !operations.readingsWait?.());
    }
    function stationText(station) {
        if (operations.readingsWait?.())
            return "A water reading may wait on this tablet. Whoever took it has to sign in here, send it and settle any problem with it first";
        return station.out_of_service
            ? "Station out of service"
            : READINESS_LABELS[readinessOf(station)];
    }
    // The server has a command for these, but the list is still the one from before it.
    const outdated = new Set();
    // The day at the centre, if it came while this screen was busy.
    let centreDay = "";
    // An answer read before a command must not arrive after it and hide it.
    function commandsLocked() {
        return (
        // A repeat goes to the booking for which it was sent, whatever the day.
        (guessed && !state.pendingCommand) ||
            state.busyAction ||
            state.busyLoad ||
            state.busyCommit ||
            outdated.has(state.selectedSessionId ?? ""));
    }
    function selectedStation() {
        if (!state.selectedStationId)
            return state.stations[0] ?? null;
        // If the chosen one is gone, somebody has to choose again.
        return (state.stations.find((s) => s.station_id === state.selectedStationId) ??
            null);
    }
    function confirmed() {
        const station = selectedStation()?.station_id;
        return station !== undefined && station === state.confirmedAt;
    }
    function replaceSession(updated) {
        const idx = state.sessions.findIndex((s) => s.session_id === updated.session_id);
        if (idx < 0) {
            state.sessions.push(updated);
            return;
        }
        // A refresh that ended first can show what happened after this answer.
        // A scan changes only the disposition.
        const shown = state.sessions[idx];
        if (updated.version < shown.version ||
            (updated.version === shown.version &&
                (updated.disposition?.revision ?? 0) <
                    (shown.disposition?.revision ?? 0)))
            return;
        const before = shown.state;
        state.sessions[idx] = updated;
        if (before === updated.state || !(before in state.counts))
            return;
        state.counts[before] -= 1;
        state.counts[updated.state] = (state.counts[updated.state] ?? 0) + 1;
    }
    /** Before the card shows somebody else, or closes. */
    function keepUnanswered() {
        const id = state.selectedSessionId;
        if (!id)
            return;
        const session = selectedSession();
        if (state.opened.length > 0 || openedLeft())
            openedSupplies.set(id, {
                opened: state.opened,
                openedKind: state.openedKind,
                openedCode: state.openedCode,
                openedQty: state.openedQty,
                openedAsk: state.openedAsk,
                openedNext: state.openedNext,
                openedMatches: state.openedMatches,
            });
        else
            openedSupplies.delete(id);
        if (!state.pendingCommand) {
            unanswered.delete(id);
            return;
        }
        unanswered.set(id, {
            // Somebody else can sit there by the time this card is open again.
            confirmedAt: null,
            finishOutcome: state.finishOutcome,
            finishReason: state.finishReason,
            undeliveredOutcome: state.undeliveredOutcome,
            undeliveredReason: state.undeliveredReason,
            opened: state.opened,
            pendingCommand: state.pendingCommand,
            actionError: state.actionError ?? "No answer came.",
            label: session
                ? `${session.source_booking_id} on ${session.service_date}`
                : (unanswered.get(id)?.label ?? "a booking"),
        });
    }
    // Everything the previous patient's card held goes with it. What has no answer yet
    // is there again as soon as somebody returns to that patient.
    function changeSelection(sessionId) {
        keepUnanswered();
        checked = null;
        checking += 1;
        typedDialyzer = "";
        state.selectedSessionId = sessionId;
        state.openedKind = "serial";
        state.openedCode = "";
        state.openedQty = "1";
        state.openedAsk = null;
        state.openedNext = [];
        state.openedMatches = [];
        state.actionNotice = null;
        const kept = sessionId ? unanswered.get(sessionId) : undefined;
        const { label: _, ...card } = kept ?? { label: "", ...emptyCard() };
        Object.assign(state, card);
        if (sessionId)
            Object.assign(state, openedSupplies.get(sessionId));
    }
    // If the next load fails, no patient of the old date may stay on screen.
    function changeDate(date) {
        if (!date)
            return;
        guessed = false;
        if (date === state.serviceDate)
            return;
        state.serviceDate = date;
        state.sessions = [];
        state.counts = {};
        changeSelection(null);
    }
    function selectSession(sessionId, restoreFocus = false) {
        if (disposed || state.busyAction || state.busyCommit)
            return;
        if (sessionId !== state.selectedSessionId)
            changeSelection(sessionId);
        render();
        if (restoreFocus) {
            const candidates = root.querySelectorAll?.("[data-session-id]");
            if (candidates) {
                for (const node of candidates) {
                    if (node.getAttribute("data-session-id") === sessionId) {
                        if (typeof node.focus === "function")
                            node.focus();
                        break;
                    }
                }
            }
        }
    }
    /** True if the list of the right day is on its way. A running action comes first. */
    function correctDay() {
        if (!guessed || !centreDay)
            return false;
        if (centreDay === state.serviceDate) {
            guessed = false;
            return false;
        }
        if (state.busyAction || state.busyCommit)
            return false;
        changeDate(centreDay);
        void refreshAll();
        return true;
    }
    /** This stops a start only. Ending and cancelling need no station. */
    function forgetStations() {
        state.stationsUnread = true;
        state.stations = state.stations.map((one) => ({
            ...one,
            readiness: "unknown",
        }));
    }
    const stationsOld = () => stationsAge() > STATIONS_LAST;
    // What the screen says about the stations, and what it said when it was drawn.
    // The seconds that are left change on every look, and nobody sees them.
    const stationsNow = () => JSON.stringify([
        state.stations.map((one) => ({
            ...one,
            readiness: readinessOf(one),
            ready_for_seconds: null,
        })),
        state.stationsUnread,
        guessed,
    ]);
    let stationsDrawn = "";
    // The last request that was already made when a stop was seen, for each station.
    const stoppedAt = new Map();
    /** Water that was released can be on hold a minute later. */
    async function lookAgain() {
        if (disposed || state.stationsAsking)
            return;
        // This tablet was asleep.
        if (stationsOld())
            forgetStations();
        if (stationsNow() !== stationsDrawn)
            render();
        await askStations(true);
        if (!disposed && stationsNow() !== stationsDrawn)
            render();
    }
    /**
     * Only a start needs the stations, so nothing else waits for them. A quiet look
     * leaves the screen to its caller.
     */
    async function askStations(quiet = false) {
        const seq = ++stationSeq;
        looking = true;
        if (!quiet)
            state.stationsAsking = true;
        const age = elapsed();
        try {
            const found = await operations.readStations();
            if (disposed)
                return;
            // Requests can be read in another order than they were made. A release counts only
            // if it was asked for after the last stop that anybody saw at that station.
            const stop = (one) => one !== undefined &&
                (one.readiness !== "released" || one.out_of_service === true);
            const shown = new Map(state.stations.map((one) => [one.station_id, one]));
            const unsure = found.stations.some((one) => !stop(one) && seq <= (stoppedAt.get(one.station_id) ?? 0));
            const late = seq <= stationsKnown;
            const news = found.stations.filter((one) => late && stop(one) && !stop(shown.get(one.station_id)));
            for (const one of found.stations)
                if (stop(one))
                    stoppedAt.set(one.station_id, stationSeq);
            // One that is not in the list any more is stopped as well.
            const there = new Set(found.stations.map((one) => one.station_id));
            const gone = state.stations.filter((one) => !there.has(one.station_id));
            for (const one of gone)
                stoppedAt.set(one.station_id, stationSeq);
            if (gone.some((one) => one.station_id === state.selectedStationId)) {
                // If it comes back, somebody has to choose it and look at the chair again.
                state.selectedStationId = GONE;
            }
            if (state.confirmedAt && !there.has(state.confirmedAt))
                state.confirmedAt = null;
            if (late) {
                const lost = gone.filter((one) => !stop(one));
                if (news.length === 0 && lost.length === 0)
                    return;
                const doubt = new Set([...news, ...lost].map((one) => one.station_id));
                state.stations = state.stations.map((one) => doubt.has(one.station_id) ? { ...one, readiness: "unknown" } : one);
                askAgain();
                return;
            }
            // A slow answer still counts until a later one is here. It can be a hold.
            stationsKnown = seq;
            if (seq === stationSeq)
                looking = false;
            state.stationsUnread = false;
            // It says how the water was when somebody asked.
            stationsAge = age;
            state.stations = byName(found.stations, (one) => one.station_id).map((one) => {
                if (stop(one) || seq > (stoppedAt.get(one.station_id) ?? 0))
                    return one;
                const before = shown.get(one.station_id);
                return before && stop(before)
                    ? before
                    : { ...one, readiness: "unknown" };
            });
            if (stationsOld())
                forgetStations();
            watchEnds();
            if (!state.selectedStationId && state.stations.length > 0)
                state.selectedStationId = state.stations[0].station_id;
            const day = found.service_date ?? "";
            state.serviceDate ||= day;
            // The clock of this device was wrong, and nobody chose this day.
            centreDay = day;
            if (correctDay())
                return;
            if (unsure)
                return askAgain();
        }
        catch {
            if (disposed || seq !== stationSeq)
                return;
            looking = false;
            // An older answer that is still on its way knows no better.
            stationsKnown = seq;
            forgetStations();
        }
        if (quiet)
            return;
        if (seq === stationSeq)
            state.stationsAsking = false;
        render();
    }
    /** Only a request that starts now can end what the last answer stopped. */
    function askAgain() {
        void askStations(!state.stationsAsking).then(() => {
            if (!disposed && stationsNow() !== stationsDrawn)
                render();
        });
        render();
    }
    async function refreshAll() {
        if (disposed)
            return;
        const seq = ++loadSeq;
        state.busyLoad = true;
        state.loadError = null;
        const stations = askStations();
        render();
        if (!state.serviceDate) {
            // The centre says which day it has. Without an answer, this device has to do.
            await Promise.race([
                stations,
                new Promise((resolve) => {
                    waiting = setTimeout(resolve, operations.patience ?? 4_000);
                }),
            ]);
            clearTimeout(waiting);
            if (disposed || seq !== loadSeq)
                return;
            if (!state.serviceDate) {
                state.serviceDate = localDate(new Date());
                guessed = true;
            }
        }
        try {
            const sessions = [];
            let counts = {};
            let cursor = null;
            do {
                const page = await operations.readRoster({
                    service_date: state.serviceDate,
                    cursor,
                    limit: 100,
                });
                if (disposed || seq !== loadSeq)
                    return;
                counts = { ...page.counts };
                sessions.push(...page.sessions);
                cursor = page.next_cursor;
            } while (cursor);
            state.busyLoad = false;
            outdated.clear();
            // The pages were read one after the other, so only the list itself is counted.
            state.counts = Object.fromEntries(Object.keys(counts).map((name) => [
                name,
                sessions.filter((one) => one.state === name).length,
            ]));
            state.sessions = sessions;
            if (!sessions.some((s) => s.session_id === state.selectedSessionId)) {
                changeSelection(sessions[0]?.session_id ?? null);
            }
            render();
        }
        catch (err) {
            if (disposed || seq !== loadSeq)
                return;
            state.busyLoad = false;
            state.loadError = formatApiFailure(err).message;
            render();
        }
    }
    async function runPreview(fileName, content) {
        // The last file may be on record. Its question stays until it has an answer.
        if (disposed || state.pendingCommit)
            return;
        const seq = ++previewSeq;
        state.busyPreview = true;
        state.previewFileName = fileName;
        state.previewCsv = content;
        state.previewDate = null;
        state.preview = null;
        state.previewError = null;
        state.importError = null;
        state.importNotice = null;
        render();
        try {
            const result = await operations.preview({ fileName, content });
            if (disposed || seq !== previewSeq)
                return;
            state.busyPreview = false;
            state.preview = result.preview;
            state.lastGoodImport = result.last_good_import;
            if (result.preview.accepted.length > 0) {
                state.previewDate = result.preview.accepted[0].service_date;
            }
            render();
        }
        catch (err) {
            if (disposed || seq !== previewSeq)
                return;
            state.busyPreview = false;
            state.preview = null;
            state.previewError = formatApiFailure(err).message;
            render();
        }
    }
    function showCommitted(res) {
        state.lastGoodImport = {
            id: res.batch.id,
            source_date: res.batch.source_date,
            received_at: res.batch.received_at,
            checksum: res.batch.checksum,
        };
        state.importNotice = `Committed ${res.bookings} booking(s) (receipt ${res.receipt.event_id}).${res.waiting ? ` ${res.waiting} of them may be a walk-in already and is not on the roster. A manager has to decide under Walk-ins.` : ""}`;
    }
    /** The file is saved. Only its own answer says which bookings wait for a manager. */
    async function readCommitted(asked, event_id) {
        state.importError = null;
        state.importNotice = `Command already saved (receipt ${event_id}).`;
        render();
        try {
            const res = await operations.commit({
                source_date: state.previewDate,
                occurred_at: asked.occurredAt,
                key: asked.key,
                checksum: state.preview.checksum,
                body: state.previewCsv,
            });
            if (disposed || state.pendingCommit !== asked)
                return;
            state.pendingCommit = null;
            showCommitted(res);
        }
        catch (err) {
            if (disposed || state.pendingCommit !== asked)
                return;
            // The file is saved either way, so a refusal must not keep the next one out.
            if (judged(err))
                state.pendingCommit = null;
            state.importError =
                "The file is saved, but its details cannot be shown now. Check again, or look under Walk-ins whether a booking waits for a manager.";
        }
        await refreshAll();
    }
    async function runCommit() {
        if (disposed ||
            state.busyAction ||
            state.busyCommit ||
            !state.preview ||
            !state.previewCsv ||
            !state.previewDate ||
            state.preview.accepted.length === 0) {
            return;
        }
        const retry = state.pendingCommit !== null;
        const pending = (state.pendingCommit ??= {
            key: nextKey(),
            occurredAt: nowIso(),
        });
        state.busyCommit = true;
        state.importError = null;
        state.importNotice = null;
        const seq = ++actionSeq;
        render();
        try {
            const res = await operations.commit({
                source_date: state.previewDate,
                occurred_at: pending.occurredAt,
                key: pending.key,
                checksum: state.preview.checksum,
                body: state.previewCsv,
            });
            if (disposed || seq !== actionSeq)
                return;
            state.busyCommit = false;
            state.pendingCommit = null;
            if (state.previewDate)
                changeDate(state.previewDate);
            showCommitted(res);
            await refreshAll();
        }
        catch (err) {
            if (disposed || seq !== actionSeq)
                return;
            state.busyCommit = false;
            const formatted = formatApiFailure(err);
            if (settled(err, formatted.retryable, retry))
                state.pendingCommit = null;
            state.importError = formatted.message;
            if (!correctDay())
                render();
        }
    }
    /** A first refusal is an answer. A repeat may be refused before its turn. */
    function settled(err, retryable, retry) {
        return (retryable !== "same_key" && !sessionEnded(err) && (!retry || judged(err)));
    }
    function transmit(command) {
        if (command.kind === "start")
            return operations.start(command.input);
        if (command.kind === "finish")
            return operations.finish(command.input);
        return operations.closeUndelivered(command.input);
    }
    /** Sends one patient's command, or once more exactly the one without an answer. */
    async function runPatientCommand(next) {
        const retry = next === null;
        const command = next ?? state.pendingCommand;
        if (disposed || commandsLocked() || !command)
            return;
        if (retry && !mayRepeat())
            return;
        if (!retry && state.pendingCommand)
            return;
        state.pendingCommand = command;
        // Each start needs its own look at the chair, also the same one again.
        if (command.kind === "start")
            state.confirmedAt = null;
        state.busyAction = true;
        state.actionError = null;
        state.actionNotice = null;
        const seq = ++actionSeq;
        render();
        try {
            const { session, receipt } = await transmit(command);
            if (disposed || seq !== actionSeq)
                return;
            state.busyAction = false;
            state.pendingCommand = null;
            // They are on record with it.
            if (command.kind === "undelivered")
                state.opened = [];
            replaceSession(session);
            const said = command.kind === "start"
                ? `Started ${session.source_booking_id}`
                : `Recorded ${session.state} for ${session.source_booking_id}`;
            state.actionNotice = `${said} (receipt ${receipt.event_id}).`;
        }
        catch (err) {
            if (disposed || seq !== actionSeq)
                return;
            state.busyAction = false;
            const formatted = formatApiFailure(err);
            if (settled(err, formatted.retryable, retry))
                state.pendingCommand = null;
            const loop = REFUSED_LOOP[formatted.code ?? ""];
            if (loop && command.kind === "start") {
                const { loop_id } = command.input.body;
                state.stations = state.stations.map((one) => one.loop_id === loop_id ? { ...one, readiness: loop } : one);
            }
            if (formatted.code === "station_out_of_service" &&
                command.kind === "start") {
                const { station_id } = command.input.body;
                state.stations = state.stations.map((one) => one.station_id === station_id
                    ? { ...one, out_of_service: true }
                    : one);
            }
            // Somebody else changed it, so nothing on this card can be used any more.
            if (state.selectedSessionId &&
                ["stale_version", "session_ended", "transition_not_allowed"].includes(formatted.code ?? ""))
                outdated.add(state.selectedSessionId);
            state.actionError = formatted.message;
        }
        keepUnanswered();
        stationsKnown = stationSeq;
        // An answer that is still on its way was asked for before this command. It could
        // bring back a draft that has started, or a station that was just refused.
        if (correctDay())
            return;
        if (state.busyLoad)
            void refreshAll();
        else if (state.stationsAsking)
            void askStations();
        else if (looking) {
            // What it saw may be a hold, so nothing is released until the next answer.
            state.stations = state.stations.map((one) => one.readiness === "released" ? { ...one, readiness: "unknown" } : one);
            void lookAgain();
        }
        render();
    }
    async function runStart() {
        if (state.pendingCommand)
            return runPatientCommand(null);
        const session = selectedSession();
        const station = selectedStation();
        if (!state.stationsAsking &&
            station?.readiness === "released" &&
            readinessOf(station) !== "released") {
            // Nobody drew this card since the release ended or the tablet slept.
            render();
            return lookAgain();
        }
        if (session?.state !== "draft" ||
            !station ||
            state.stationsAsking ||
            !confirmed() ||
            !isReady(station))
            return;
        if (state.opened.length > 0 || openedLeft()) {
            state.actionError =
                "Supplies are still listed as opened. A start does not record them. Remove each one here, and scan it with the dialyzer after the start if it is used.";
            render();
            return;
        }
        return runPatientCommand({
            kind: "start",
            input: {
                session_id: session.session_id,
                key: nextKey(),
                version: session.version,
                body: {
                    occurred_at: nowIso(),
                    station_id: station.station_id,
                    loop_id: station.loop_id,
                    loop_version: station.loop_version,
                    patient_confirmed: true,
                },
            },
        });
    }
    async function runFinish() {
        if (state.pendingCommand)
            return runPatientCommand(null);
        const session = selectedSession();
        if (disposed || commandsLocked() || session?.state !== "started")
            return;
        const reason = normalizeReasonCode(state.finishReason);
        if (state.finishOutcome === "shortened" && !reason) {
            state.actionError = "Shortened outcome requires a reason code.";
            render();
            return;
        }
        return runPatientCommand({
            kind: "finish",
            input: {
                session_id: session.session_id,
                key: nextKey(),
                version: session.version,
                body: {
                    occurred_at: nowIso(),
                    outcome: state.finishOutcome,
                    reason: state.finishOutcome === "completed" ? reason || null : reason,
                },
            },
        });
    }
    function addOpenedLot(lot, ask, serial) {
        const quantity = serial ? "1" : ask.qty.trim();
        state.opened.push({
            supply: {
                line_id: nextKey(),
                item_id: lot.item_id,
                lot_id: lot.lot_id,
                quantity,
                ...(serial ? { serial } : {}),
            },
            label: `${lot.item_code} · ${serial ?? `lot ${lot.lot_code}`} · qty ${quantity}`,
        });
        leaveOpened();
    }
    /** A supply that somebody typed or looked up, and that is not in the list yet. */
    function openedLeft() {
        return (state.openedCode.trim() !== "" ||
            state.openedAsk !== null ||
            state.openedNext.length > 0);
    }
    function leaveOpened() {
        state.openedAsk = null;
        state.openedMatches = [];
    }
    /** After each change of the screen, so that no scanned code is forgotten. */
    function nextOpened() {
        if (disposed ||
            state.busyAction ||
            state.busyCommit ||
            state.pendingCommand ||
            state.openedAsk ||
            !selectedSession())
            return;
        const next = state.openedNext.shift();
        if (next)
            void runAddOpened(next);
    }
    // A scanner does not wait for the server, so its next code has to find the field.
    let lookingUp = false;
    /** What was typed or scanned gets its turn. */
    function enterOpened() {
        const ask = {
            kind: state.openedKind,
            code: state.openedCode.trim(),
            qty: state.openedQty,
        };
        if (disposed || state.pendingCommand || !ask.code)
            return;
        if (state.busyAction && !lookingUp)
            return;
        state.openedCode = "";
        const open = state.openedAsk;
        // A label names one unit, so reading it again is no second one. Two packs of a lot
        // have the same code, so each scan of a lot counts.
        const name = ask.code.toUpperCase();
        const same = (one) => one?.kind === "serial" && one.code.toUpperCase() === name;
        if (ask.kind === "serial") {
            if (open && same(open) && !lookingUp && !state.busyCommit)
                return void runAddOpened(open);
            if (same(open) ||
                state.openedNext.some(same) ||
                state.opened.some((o) => o.supply.serial?.toUpperCase() === name)) {
                render();
                return;
            }
        }
        // Another one would take its place, and its waste would never be recorded.
        if (open || state.busyCommit) {
            state.openedNext.push(ask);
            render();
            return;
        }
        void runAddOpened(ask);
    }
    async function runAddOpened(ask) {
        const { code } = ask;
        leaveOpened();
        state.openedAsk = ask;
        const byLabel = ask.kind === "serial";
        const seq = ++actionSeq;
        const session = state.selectedSessionId;
        // If another card is shown by now, the supply stays with its own booking, undecided.
        const gone = () => disposed || seq !== actionSeq || session !== state.selectedSessionId;
        state.busyAction = lookingUp = true;
        state.actionError = null;
        render();
        root
            .querySelector('[data-roster-opened-code="true"]')
            ?.focus();
        let error = null;
        const leave = () => {
            if (disposed || seq !== actionSeq)
                return;
            state.busyAction = lookingUp = false;
            if (!correctDay())
                render();
        };
        try {
            if (byLabel) {
                const unit = await operations.readSerial({ serial: code });
                const lots = unit.lot_code
                    ? (await operations.findLots({ code: unit.lot_code })).lots
                    : [];
                if (gone())
                    return leave();
                const lot = lots.find((item) => item.item_code === unit.item_code);
                if (lot)
                    addOpenedLot(lot, ask, unit.serial);
                else
                    error =
                        "Only the centre's own dialyzers can be recorded as opened here.";
            }
            else {
                const { lots } = await operations.findLots({ code });
                if (gone())
                    return leave();
                if (lots.length === 1)
                    addOpenedLot(lots[0], ask);
                else if (lots.length > 1)
                    state.openedMatches = lots;
                else
                    error = `No lot has the code ${code}.`;
            }
        }
        catch (err) {
            if (gone())
                return leave();
            error = formatApiFailure(err).message;
        }
        state.busyAction = lookingUp = false;
        state.actionError = error;
        if (correctDay())
            return;
        render();
    }
    /** Without `adding`, only what is left from before the start or the end is listed. */
    function buildOpenedSection(adding = true) {
        const box = el("div");
        box.appendChild(el("h4", undefined, "Supplies already opened"));
        const row = el("div", "dc-row");
        const kind = el("select");
        kind.disabled = state.busyAction;
        kind.setAttribute("data-roster-opened-kind", "true");
        kind.setAttribute("aria-label", "How the supply is identified");
        for (const [val, label] of [
            ["serial", "Labelled dialyzer"],
            ["lot", "Other supply, by lot"],
        ]) {
            const opt = el("option", undefined, label);
            opt.value = val;
            opt.selected = val === state.openedKind;
            kind.appendChild(opt);
        }
        kind.addEventListener("change", () => {
            state.openedKind = kind.value;
            render();
        }, { signal });
        row.appendChild(kind);
        const code = el("input");
        code.type = "text";
        code.disabled = state.busyAction && !lookingUp;
        code.value = state.openedCode;
        code.placeholder =
            state.openedKind === "serial" ? "Scan the label" : "Scan the lot code";
        code.setAttribute("aria-label", code.placeholder);
        code.setAttribute("data-roster-opened-code", "true");
        code.addEventListener("input", () => {
            state.openedCode = code.value;
        }, { signal });
        code.addEventListener("keydown", (event) => {
            if (event.key !== "Enter")
                return;
            event.preventDefault();
            enterOpened();
        }, { signal });
        row.appendChild(code);
        if (state.openedKind === "lot") {
            const qty = el("input");
            qty.type = "text";
            qty.disabled = state.busyAction;
            qty.value = state.openedQty;
            qty.setAttribute("aria-label", "Quantity opened");
            qty.setAttribute("data-roster-opened-qty", "true");
            qty.addEventListener("input", () => {
                state.openedQty = qty.value;
            }, { signal });
            row.appendChild(qty);
        }
        const add = el("button", "dc-btn", "Add opened supply");
        add.type = "button";
        add.disabled = state.busyAction;
        add.setAttribute("data-roster-opened-add", "true");
        add.addEventListener("click", enterOpened, { signal });
        row.appendChild(add);
        if (adding || state.openedCode.trim())
            box.appendChild(row);
        if (!adding)
            box.appendChild(el("p", "dc-banner dc-banner-warn", "These are still listed on this tablet. Look first at what is recorded for this session. Record only what is missing there, then remove each one here. If it cannot be recorded, tell whoever counts the stock."));
        for (const lot of state.openedMatches) {
            const choose = el("button", "dc-btn", `Add ${lot.item_code}`);
            choose.type = "button";
            choose.disabled = state.busyAction;
            choose.setAttribute("data-roster-opened-choice", lot.lot_id);
            choose.addEventListener("click", () => {
                addOpenedLot(lot, state.openedAsk);
                render();
            }, { signal });
            box.appendChild(choose);
        }
        const ask = state.openedAsk;
        if (ask) {
            const next = state.openedNext.map((one) => one.code).join(", ");
            const left = el("div", undefined, `${ask.code} ${lookingUp ? "is looked up" : "was not added"}.${next ? ` After that comes ${next}.` : ""} `);
            left.setAttribute("role", "status");
            left.setAttribute("data-roster-opened-left", ask.code);
            const leave = el("button", "dc-btn", `${ask.code} was not opened`);
            leave.type = "button";
            leave.disabled = state.busyAction;
            leave.setAttribute("data-roster-opened-leave", "true");
            leave.addEventListener("click", () => {
                leaveOpened();
                state.actionError = null;
                render();
            }, { signal });
            if (!lookingUp && !state.openedMatches.length) {
                const again = el("button", "dc-btn", `Look up ${ask.code} again`);
                again.type = "button";
                again.disabled = state.busyAction || state.busyCommit;
                again.setAttribute("data-roster-opened-again", "true");
                again.addEventListener("click", () => void runAddOpened(ask), {
                    signal,
                });
                left.appendChild(again);
            }
            left.appendChild(leave);
            box.appendChild(left);
        }
        else if (state.openedNext.length) {
            const next = state.openedNext.map((one) => one.code).join(", ");
            const wait = el("div", undefined, `Scanned, and looked up next: ${next}`);
            wait.setAttribute("role", "status");
            wait.setAttribute("data-roster-opened-next", "true");
            box.appendChild(wait);
        }
        const list = el("ul");
        for (const entry of state.opened) {
            const item = el("li", undefined, `${entry.label} `);
            const remove = el("button", "dc-btn", "Remove");
            remove.type = "button";
            remove.disabled = state.busyAction;
            remove.setAttribute("data-roster-opened-remove", "true");
            remove.setAttribute("aria-label", `Remove ${entry.label}`);
            remove.addEventListener("click", () => {
                state.opened = state.opened.filter((other) => other !== entry);
                render();
            }, { signal });
            item.appendChild(remove);
            list.appendChild(item);
        }
        box.appendChild(list);
        return box;
    }
    async function runCloseUndelivered() {
        if (state.pendingCommand)
            return runPatientCommand(null);
        const session = selectedSession();
        if (disposed || commandsLocked() || session?.state !== "draft")
            return;
        const reason = normalizeReasonCode(state.undeliveredReason);
        if (!reason) {
            state.actionError =
                "Cancelled and missed outcomes require a reason code.";
            render();
            return;
        }
        if (openedLeft()) {
            state.actionError =
                "An opened supply was not added. Add it, or say that it was not opened.";
            render();
            return;
        }
        return runPatientCommand({
            kind: "undelivered",
            input: {
                booking_id: session.booking_id,
                key: nextKey(),
                version: session.version,
                body: {
                    occurred_at: nowIso(),
                    outcome: state.undeliveredOutcome,
                    reason,
                    opened: state.opened.map((entry) => entry.supply),
                },
            },
        });
    }
    async function runCheckReceipt(slot) {
        const asked = state[slot];
        if (disposed || !asked)
            return;
        const key = "input" in asked ? asked.input.key : asked.key;
        const file = slot === "pendingCommit";
        const say = (error, notice) => {
            if (file) {
                state.importError = error;
                state.importNotice = notice;
            }
            else {
                state.actionError = error;
                state.actionNotice = notice;
            }
        };
        try {
            const receipt = await operations.readReceipt({ key });
            // Somebody may have gone on to another patient or command meanwhile.
            if (disposed || state[slot] !== asked)
                return;
            if ("occurredAt" in asked)
                return readCommitted(asked, receipt.event_id);
            if (asked.kind === "undelivered")
                state.opened = [];
            state[slot] = null;
            keepUnanswered();
            if (state.selectedSessionId)
                outdated.add(state.selectedSessionId);
            say(null, `Command already saved (receipt ${receipt.event_id}).`);
            await refreshAll();
        }
        catch (err) {
            if (disposed || state[slot] !== asked)
                return;
            const missing = err?.status === 404;
            say(missing
                ? "The server does not have it yet, and may still be working on it. Send it again. The same command never counts twice."
                : `Receipt lookup for ${key}: ${formatApiFailure(err).message}`, null);
            render();
        }
    }
    function receiptButton(slot, attribute) {
        const button = el("button", "dc-btn", "Check saved receipt");
        button.type = "button";
        button.disabled = state.busyAction || state.busyCommit;
        button.setAttribute(attribute, "true");
        button.addEventListener("click", () => void runCheckReceipt(slot), {
            signal,
        });
        return button;
    }
    function buildLastImportSection() {
        const box = el("section", "dc-card");
        box.setAttribute("data-roster-last-import", "true");
        box.appendChild(el("h2", undefined, "Last Successful Import"));
        if (!state.lastGoodImport) {
            box.appendChild(el("p", undefined, "Shown here after you preview or save a file."));
            return box;
        }
        const dl = el("dl", "dc-kv");
        for (const [k, v] of [
            ["Import ID", state.lastGoodImport.id],
            ["Source Date", state.lastGoodImport.source_date],
            ["Received At", state.lastGoodImport.received_at],
            ["Checksum", state.lastGoodImport.checksum],
        ]) {
            dl.appendChild(el("dt", undefined, k));
            dl.appendChild(el("dd", undefined, v));
        }
        box.appendChild(dl);
        return box;
    }
    function buildImportSection() {
        const card = el("section", "dc-card");
        card.setAttribute("data-roster-import", "true");
        card.appendChild(el("h2", undefined, "Roster CSV Import & Preview"));
        const controls = el("div", "dc-row");
        const fileLabel = el("label", undefined, "CSV file: ");
        const fileInput = el("input");
        fileInput.type = "file";
        fileInput.accept = ".csv,text/csv";
        fileInput.setAttribute("data-roster-file", "true");
        fileInput.disabled = state.busyCommit || state.pendingCommit !== null;
        fileInput.addEventListener("change", async () => {
            const file = fileInput.files?.[0] ?? null;
            if (!file)
                return;
            await runPreview(file.name, await file.text());
        }, { signal });
        fileLabel.appendChild(fileInput);
        controls.appendChild(fileLabel);
        const replaceBtn = el("button", "dc-btn", "Replace CSV file");
        replaceBtn.type = "button";
        replaceBtn.setAttribute("data-roster-replace", "true");
        replaceBtn.disabled = state.busyCommit || state.pendingCommit !== null;
        replaceBtn.addEventListener("click", () => {
            fileInput.value = "";
            fileInput.click();
        }, { signal });
        controls.appendChild(replaceBtn);
        card.appendChild(controls);
        if (state.previewFileName) {
            card.appendChild(el("p", undefined, `Selected file: ${state.previewFileName}`));
        }
        if (state.busyPreview) {
            card.appendChild(el("div", "dc-banner dc-banner-info", "Previewing CSV…"));
        }
        if (state.previewError) {
            const errBox = el("div", "dc-banner dc-banner-error", `Preview failed (prior import unchanged): ${state.previewError}`);
            errBox.setAttribute("role", "alert");
            errBox.setAttribute("data-roster-preview-error", "true");
            card.appendChild(errBox);
        }
        if (state.preview) {
            const p = state.preview;
            const stats = el("div", "dc-stats");
            const addStat = (label, value, attr) => {
                const s = el("div", "dc-stat");
                s.setAttribute(attr, String(value));
                s.appendChild(el("span", "dc-stat-label", label));
                s.appendChild(el("span", "dc-stat-value", String(value)));
                stats.appendChild(s);
            };
            addStat("Expected rows", p.expected, "data-stat-expected");
            addStat("Accepted bookings", p.accepted.length, "data-stat-accepted");
            addStat("Duplicate lines", p.duplicates.length, "data-stat-duplicates");
            const grouped = groupRejectedLines(p.rejected);
            addStat("Rejected lines", grouped.length, "data-stat-rejected");
            card.appendChild(stats);
            if (p.duplicates.length > 0) {
                const dup = el("p", "dc-banner dc-banner-info", `Duplicate lines (ignored): ${p.duplicates.join(", ")}`);
                dup.setAttribute("data-roster-duplicates", "true");
                card.appendChild(dup);
            }
            if (grouped.length > 0) {
                const rejWrap = el("div", "dc-banner dc-banner-error");
                rejWrap.setAttribute("data-roster-rejected", "true");
                rejWrap.appendChild(el("strong", undefined, "Rejected lines:"));
                const ul = el("ul");
                for (const group of grouped) {
                    const details = group.errors
                        .map((e) => (e.field ? `${e.code} (${e.field})` : e.code))
                        .join(", ");
                    const li = el("li", undefined, `Line ${group.line}: ${details}`);
                    li.setAttribute("data-rejected-line", String(group.line));
                    ul.appendChild(li);
                }
                rejWrap.appendChild(ul);
                card.appendChild(rejWrap);
            }
            for (const [text, name, look] of [
                [state.importError, "error", "error"],
                [state.importNotice, "notice", "ok"],
            ]) {
                if (!text)
                    continue;
                const box = el("div", `dc-banner dc-banner-${look}`, text);
                box.setAttribute("role", name === "error" ? "alert" : "status");
                box.setAttribute(`data-roster-import-${name}`, "true");
                card.appendChild(box);
            }
            const commitBtn = el("button", "dc-btn dc-btn-primary", state.busyCommit
                ? "Committing…"
                : state.pendingCommit
                    ? "Retry commit (same key)"
                    : "Commit accepted bookings");
            commitBtn.type = "button";
            commitBtn.setAttribute("data-roster-commit", "true");
            commitBtn.disabled =
                state.busyCommit ||
                    state.busyAction ||
                    state.busyPreview ||
                    p.accepted.length === 0;
            commitBtn.addEventListener("click", () => void runCommit(), { signal });
            card.appendChild(commitBtn);
            if (state.pendingCommit)
                card.appendChild(receiptButton("pendingCommit", "data-roster-check-commit"));
        }
        return card;
    }
    function buildRosterListSection() {
        const card = el("section", "dc-card");
        card.setAttribute("data-roster-bookings", "true");
        card.appendChild(el("h2", undefined, "Chairside Roster"));
        const filterRow = el("div", "dc-row");
        const dateLabel = el("label", undefined, "Service date: ");
        const dateInput = el("input");
        dateInput.type = "date";
        dateInput.value = state.serviceDate;
        dateInput.setAttribute("data-roster-date", "true");
        dateInput.disabled = state.busyAction || state.busyCommit;
        dateInput.addEventListener("change", () => {
            changeDate(dateInput.value);
            void refreshAll();
        }, { signal });
        dateLabel.appendChild(dateInput);
        filterRow.appendChild(dateLabel);
        const refreshBtn = el("button", "dc-btn", state.busyLoad ? "Loading…" : "Refresh");
        refreshBtn.type = "button";
        refreshBtn.setAttribute("data-roster-refresh", "true");
        refreshBtn.disabled =
            state.busyLoad || state.busyAction || state.busyCommit;
        refreshBtn.addEventListener("click", () => void refreshAll(), { signal });
        filterRow.appendChild(refreshBtn);
        card.appendChild(filterRow);
        if (guessed) {
            const box = el("div", "dc-banner dc-banner-warn", `The centre has not said which day it is. ${state.serviceDate} is the day of this tablet. Check it before you record anything. `);
            box.setAttribute("role", "alert");
            const right = el("button", "dc-btn", "This is the right day");
            right.type = "button";
            right.setAttribute("data-roster-day-right", "true");
            right.addEventListener("click", () => {
                guessed = false;
                render();
            }, { signal });
            box.appendChild(right);
            card.appendChild(box);
        }
        if (state.loadError) {
            const box = el("div", "dc-banner dc-banner-error", state.loadError);
            box.setAttribute("role", "alert");
            box.setAttribute("data-roster-load-error", "true");
            card.appendChild(box);
        }
        const open = [...unanswered]
            .filter(([id]) => id !== state.selectedSessionId)
            .map(([, one]) => one.label);
        if (open.length) {
            const box = el("div", "dc-banner dc-banner-warn", `No answer yet for ${open.join(", ")}. Open it and send it again.`);
            box.setAttribute("role", "status");
            box.setAttribute("data-roster-unanswered", String(open.length));
            card.appendChild(box);
        }
        if (Object.keys(state.counts).length > 0) {
            const stats = el("div", "dc-stats");
            for (const [key, value] of Object.entries(state.counts)) {
                const s = el("div", "dc-stat");
                s.setAttribute(`data-count-${key}`, String(value));
                s.appendChild(el("span", "dc-stat-label", key));
                s.appendChild(el("span", "dc-stat-value", String(value)));
                stats.appendChild(s);
            }
            card.appendChild(stats);
        }
        if (state.sessions.length === 0) {
            card.appendChild(el("p", undefined, "No sessions loaded for this service date."));
            return card;
        }
        const list = el("ul", "dc-list");
        list.setAttribute("role", "listbox");
        list.setAttribute("aria-label", "Sessions");
        state.sessions.forEach((session, idx) => {
            const li = el("li");
            const btn = el("button", "dc-list-item");
            btn.type = "button";
            btn.setAttribute("role", "option");
            btn.setAttribute("aria-selected", session.session_id === state.selectedSessionId ? "true" : "false");
            btn.setAttribute("data-session-id", session.session_id);
            btn.setAttribute("data-booking-id", session.source_booking_id);
            const left = el("span", undefined, `${session.source_booking_id} · ${session.patient_ref} · Shift ${session.shift_code} · ${session.booked_service}`);
            btn.appendChild(left);
            const badge = el("span", `dc-badge dc-badge-${session.state}`, STATE_LABELS[session.state]);
            badge.setAttribute("data-session-state", session.state);
            btn.appendChild(badge);
            btn.addEventListener("click", () => selectSession(session.session_id), {
                signal,
            });
            btn.addEventListener("keydown", (event) => {
                const ke = event;
                if (ke.key === "ArrowDown" && idx + 1 < state.sessions.length) {
                    ke.preventDefault();
                    selectSession(state.sessions[idx + 1].session_id, true);
                }
                else if (ke.key === "ArrowUp" && idx - 1 >= 0) {
                    ke.preventDefault();
                    selectSession(state.sessions[idx - 1].session_id, true);
                }
            }, { signal });
            li.appendChild(btn);
            list.appendChild(li);
        });
        card.appendChild(list);
        return card;
    }
    /** Who sits at this station is looked at before each start, also before a repeat. */
    function drawConfirm(card, place) {
        const confirmWrap = el("div", "dc-row");
        confirmWrap.style.marginTop = "12px";
        const confirmLabel = el("label");
        const confirmBox = el("input");
        confirmBox.type = "checkbox";
        confirmBox.checked = place !== null && state.confirmedAt === place;
        confirmBox.disabled = place === null;
        confirmBox.setAttribute("data-roster-confirm", "true");
        confirmBox.addEventListener("change", () => {
            state.confirmedAt = confirmBox.checked ? place : null;
            render();
        }, { signal });
        confirmLabel.appendChild(confirmBox);
        confirmLabel.appendChild(doc.createTextNode(" Confirm patient identity matches chairside"));
        confirmWrap.appendChild(confirmLabel);
        card.appendChild(confirmWrap);
    }
    /** What was sent can still start somebody, so the chair is looked at once more. */
    function mayRepeat() {
        const sent = state.pendingCommand;
        return (sent?.kind !== "start" || state.confirmedAt === sent.input.body.station_id);
    }
    function buildChairsideSection() {
        const card = el("section", "dc-card");
        card.setAttribute("data-roster-chairside", "true");
        card.appendChild(el("h2", undefined, "Patient Confirmation & Session"));
        if (state.actionError) {
            const err = el("div", "dc-banner dc-banner-error", state.actionError);
            err.setAttribute("role", "alert");
            err.setAttribute("data-roster-action-error", "true");
            card.appendChild(err);
        }
        if (state.pendingCommand && !state.busyAction) {
            const { kind, input } = state.pendingCommand;
            const running = selectedSession();
            if (!running || (kind === "start" && running.state !== "draft")) {
                const label = unanswered.get(state.selectedSessionId ?? "")?.label;
                const what = kind === "start" ? "started" : fromCode(input.body.outcome);
                const sent = el("p", undefined, `Sent without an answer: ${label ?? "a booking"}, ${what}${kind === "start" ? ` at station ${named(input.body.station_id)}` : ""}.`);
                sent.setAttribute("data-roster-sent-command", "true");
                card.appendChild(sent);
            }
            if (state.pendingCommand.kind === "start") {
                const { station_id } = state.pendingCommand.input.body;
                const there = state.stations.find((s) => s.station_id === station_id);
                if (there && !isReady(there)) {
                    const stopped = el("div", "dc-banner dc-banner-warn", `Nobody can start at station ${named(station_id)} now. ${stationText(there)}. Check receipt first: the start may be saved already. If it is not, sending it again is a new try, and the server refuses it as long as the station is stopped.`);
                    stopped.setAttribute("role", "alert");
                    stopped.setAttribute("data-roster-sent-stopped", "true");
                    card.appendChild(stopped);
                }
                drawConfirm(card, there ? station_id : null);
            }
            const pRow = el("div", "dc-row");
            const again = el("button", "dc-btn", "Send it again");
            again.type = "button";
            again.disabled = commandsLocked() || !mayRepeat();
            again.setAttribute("data-roster-send-again", "true");
            again.addEventListener("click", () => void runPatientCommand(null), {
                signal,
            });
            pRow.appendChild(again);
            pRow.appendChild(receiptButton("pendingCommand", "data-roster-check-receipt"));
            card.appendChild(pRow);
        }
        if (state.actionNotice) {
            const ok = el("div", "dc-banner dc-banner-ok", state.actionNotice);
            ok.setAttribute("data-roster-action-notice", "true");
            card.appendChild(ok);
        }
        const session = selectedSession();
        if (!session) {
            card.appendChild(el("p", undefined, "Select a session from the roster."));
            return card;
        }
        const dl = el("dl", "dc-kv");
        const pairs = [
            ["Booking ID", session.source_booking_id],
            ["Patient Ref", session.patient_ref],
            ["Service Date", session.service_date],
            ["Shift", session.shift_code],
            ["Service", session.booked_service],
            ["Payer", session.payer_code],
            ["State", `${STATE_LABELS[session.state]} (v${session.version})`],
        ];
        if (session.reason)
            pairs.push(["Reason", session.reason]);
        if (session.disposition) {
            // The price is the work of billing, and nobody here can add it.
            pairs.push([
                "For billing",
                session.disposition.review_reasons.includes("missing_scan")
                    ? "No dialyzer was recorded, so billing has to look at it."
                    : "The dialyzer is recorded.",
            ]);
        }
        for (const [k, v] of pairs) {
            dl.appendChild(el("dt", undefined, k));
            dl.appendChild(el("dd", undefined, v));
        }
        card.appendChild(dl);
        drawHistory(card, session);
        card.appendChild(el("div", "dc-banner dc-banner-info", "ABHA is optional and never blocks care delivery."));
        if (session.state === "draft" && state.stationsUnread) {
            const unread = el("div", "dc-banner dc-banner-warn", "The stations and their water could not be read. Nobody can start until they are. Refresh to try again.");
            unread.setAttribute("role", "status");
            unread.setAttribute("data-roster-stations-unread", "true");
            card.appendChild(unread);
        }
        const sentTo = state.pendingCommand?.kind === "start"
            ? state.pendingCommand.input.body.station_id
            : null;
        if (session.state === "draft") {
            const station = selectedStation();
            const stationField = el("div", "dc-row");
            const sLabel = el("label", undefined, "Station / loop: ");
            const sSelect = el("select");
            sSelect.setAttribute("data-roster-station-select", "true");
            if (!station)
                sSelect.appendChild(el("option", undefined, "Choose"));
            for (const st of state.stations) {
                const opt = el("option", undefined, `${named(st.station_id)} · ${stationText(st)}`);
                opt.value = st.station_id;
                if (st.station_id === station?.station_id)
                    opt.selected = true;
                sSelect.appendChild(opt);
            }
            sSelect.addEventListener("change", () => {
                state.selectedStationId = sSelect.value;
                state.confirmedAt = null;
                render();
            }, { signal });
            sLabel.appendChild(sSelect);
            stationField.appendChild(sLabel);
            if (sentTo) {
                // The choice belongs to the next start, not to the one that was sent.
                const place = el("p", "dc-banner dc-banner-warn", `Sent for station ${named(sentTo)}. A repeat goes to the same station.`);
                place.setAttribute("data-roster-sent-station", "true");
                card.appendChild(place);
            }
            else
                card.appendChild(stationField);
            if (station && !sentTo) {
                const loopBadge = el("div", `dc-badge dc-badge-${station.out_of_service ? "held" : readinessOf(station)}`, stationText(station));
                loopBadge.setAttribute("data-station-ready", String(isReady(station)));
                loopBadge.style.marginTop = "8px";
                loopBadge.setAttribute("data-loop-readiness", readinessOf(station));
                card.appendChild(loopBadge);
            }
            if (operations.checkDialyzer)
                drawDialyzerCheck(card, session);
            if (!sentTo)
                drawConfirm(card, station?.station_id ?? null);
            const startBtn = el("button", "dc-btn dc-btn-primary", state.busyAction
                ? "Starting…"
                : state.pendingCommand?.kind === "start"
                    ? "Retry start (same key)"
                    : "Start dialysis session");
            startBtn.type = "button";
            startBtn.style.marginTop = "10px";
            startBtn.setAttribute("data-roster-start", "true");
            startBtn.disabled =
                commandsLocked() ||
                    !mayRepeat() ||
                    (!state.pendingCommand &&
                        (!station ||
                            state.stationsAsking ||
                            !isReady(station) ||
                            !confirmed()));
            startBtn.addEventListener("click", () => void runStart(), { signal });
            card.appendChild(startBtn);
            card.appendChild(el("hr", "dc-divider"));
            const undel = el("section");
            undel.setAttribute("data-roster-undelivered-section", "true");
            undel.appendChild(el("h3", undefined, "Close Draft (Cancelled / Missed)"));
            const uRow = el("div", "dc-row");
            const uSelect = el("select");
            uSelect.setAttribute("data-roster-undelivered-select", "true");
            for (const [val, label] of [
                ["cancelled", "Cancelled"],
                ["missed", "Missed"],
            ]) {
                const opt = el("option", undefined, label);
                opt.value = val;
                if (val === state.undeliveredOutcome)
                    opt.selected = true;
                uSelect.appendChild(opt);
            }
            uSelect.addEventListener("change", () => {
                state.undeliveredOutcome = uSelect.value;
            }, { signal });
            uRow.appendChild(uSelect);
            const uReason = el("input");
            uReason.type = "text";
            uReason.placeholder = "Reason code (e.g. patient_absent)";
            uReason.value = state.undeliveredReason;
            uReason.setAttribute("data-roster-undelivered-reason", "true");
            uReason.addEventListener("input", () => {
                state.undeliveredReason = uReason.value;
            }, { signal });
            uRow.appendChild(uReason);
            const uBtn = el("button", "dc-btn", state.pendingCommand?.kind === "undelivered"
                ? "Retry close (same key)"
                : "Record outcome");
            uBtn.type = "button";
            uBtn.setAttribute("data-roster-undelivered-submit", "true");
            uBtn.disabled = commandsLocked();
            uBtn.addEventListener("click", () => void runCloseUndelivered(), {
                signal,
            });
            uRow.appendChild(uBtn);
            undel.appendChild(buildOpenedSection());
            undel.appendChild(uRow);
            card.appendChild(undel);
        }
        const { openScan } = operations;
        if (openScan &&
            ["started", "completed", "shortened"].includes(session.state)) {
            const scan = el("button", "dc-btn", "Scan dialyzer and kit");
            scan.type = "button";
            scan.disabled =
                state.busyAction || guessed || outdated.has(session.session_id);
            scan.setAttribute("data-roster-open-scan", "true");
            scan.addEventListener("click", () => openScan(session), { signal });
            card.appendChild(scan);
        }
        if (session.state !== "draft" &&
            (state.opened.length > 0 || openedLeft())) {
            const kept = buildOpenedSection(false);
            kept.setAttribute("data-roster-opened-kept", "true");
            card.appendChild(kept);
        }
        if (session.state === "started") {
            card.appendChild(el("hr", "dc-divider"));
            const fin = el("section");
            fin.setAttribute("data-roster-outcome-section", "true");
            fin.appendChild(el("h3", undefined, "Finish Started Session"));
            const fRow = el("div", "dc-row");
            const fSelect = el("select");
            fSelect.setAttribute("data-roster-outcome-select", "true");
            for (const [val, label] of [
                ["completed", "Completed"],
                ["shortened", "Shortened"],
            ]) {
                const opt = el("option", undefined, label);
                opt.value = val;
                if (val === state.finishOutcome)
                    opt.selected = true;
                fSelect.appendChild(opt);
            }
            fSelect.addEventListener("change", () => {
                state.finishOutcome = fSelect.value;
            }, { signal });
            fRow.appendChild(fSelect);
            const fReason = el("input");
            fReason.type = "text";
            fReason.placeholder = "Reason (required if shortened)";
            fReason.value = state.finishReason;
            fReason.setAttribute("data-roster-finish-reason", "true");
            fReason.addEventListener("input", () => {
                state.finishReason = fReason.value;
            }, { signal });
            fRow.appendChild(fReason);
            const fBtn = el("button", "dc-btn dc-btn-primary", state.pendingCommand?.kind === "finish"
                ? "Retry finish (same key)"
                : "Finish session");
            fBtn.type = "button";
            fBtn.setAttribute("data-roster-end-session", "true");
            fBtn.disabled = commandsLocked();
            fBtn.addEventListener("click", () => void runFinish(), { signal });
            fRow.appendChild(fBtn);
            fin.appendChild(fRow);
            card.appendChild(fin);
        }
        return card;
    }
    let bookings = null;
    /** The original booking of a moved session, and every later one. */
    function drawHistory(card, session) {
        if (!operations.readHistory)
            return;
        const of = `${session.session_id}/${session.version}`;
        if (bookings?.of !== of) {
            bookings = { of, found: null, failed: false };
            const mine = bookings;
            const show = (found) => {
                if (disposed || bookings !== mine)
                    return;
                mine.found = found;
                mine.failed = !found;
                if (!found || found.moves.length)
                    render();
            };
            operations
                .readHistory({ session_id: session.session_id })
                .then(show, () => show(null));
        }
        if (bookings.failed) {
            card.appendChild(el("p", undefined, "Whether this booking was moved is not known now."));
            return;
        }
        if (!bookings.found?.moves.length)
            return;
        const { bookings: all, moves } = bookings.found;
        card.appendChild(el("h3", undefined, "This booking was moved"));
        const list = el("ol", "dc-list");
        list.setAttribute("data-roster-history", String(all.length));
        for (const one of all) {
            const cause = moves.find((m) => m.to_session_id === one.session_id);
            const text = [
                `${one.service_date}, ${one.shift_code}: ${one.source_booking_id}, ${STATE_LABELS[one.state].toLowerCase()}.`,
                cause
                    ? `Agreed ${new Date(cause.decided_at).toLocaleString()}, because: ${fromCode(cause.incident_reason)}.`
                    : "The original booking.",
                one.session_id === session.session_id ? "You see this one." : "",
            ];
            list.appendChild(el("li", undefined, text.filter(Boolean).join(" ")));
        }
        card.appendChild(list);
    }
    async function runDialyzerCheck(session, code) {
        const serial = code.trim();
        if (!serial || !operations.checkDialyzer)
            return;
        const mine = ++checking;
        // The next scan starts with an empty field.
        typedDialyzer = "";
        // The last answer was about another dialyzer.
        checked = null;
        render();
        let ok = false;
        let text;
        try {
            const found = await operations.checkDialyzer({
                session_id: session.session_id,
                serial,
            });
            ok = found.problem === null;
            text = sayCheck(found);
        }
        catch (error) {
            text =
                refusal(error, { not_found: `${serial} is not known here.` }) ??
                    "No answer. This dialyzer was not checked.";
        }
        if (disposed || mine !== checking)
            return;
        checked = { session: session.session_id, ok, text };
        render();
    }
    function drawDialyzerCheck(card, session) {
        const label = el("label", undefined, "Check the dialyzer before the start: ");
        const input = el("input");
        input.type = "text";
        input.setAttribute("data-roster-dialyzer", "true");
        input.value = typedDialyzer;
        input.addEventListener("input", () => (typedDialyzer = input.value), {
            signal,
        });
        const check = () => void runDialyzerCheck(session, input.value);
        input.addEventListener("keydown", (event) => {
            if (event.key !== "Enter")
                return;
            event.preventDefault();
            check();
        }, { signal });
        label.appendChild(input);
        const button = el("button", "dc-btn", "Check");
        button.type = "button";
        button.setAttribute("data-roster-dialyzer-check", "true");
        button.addEventListener("click", check, { signal });
        const row = el("div", "dc-row");
        row.style.marginTop = "12px";
        row.appendChild(label);
        row.appendChild(button);
        card.appendChild(row);
        if (checked?.session !== session.session_id)
            return;
        const note = el("p", `dc-banner dc-banner-${checked.ok ? "ok" : "error"}`, checked.text);
        note.setAttribute("role", checked.ok ? "status" : "alert");
        note.setAttribute("data-roster-dialyzer-answer", checked.ok ? "ok" : "stop");
        card.appendChild(note);
    }
    function render() {
        if (disposed)
            return;
        if (state.stations.length > 0 && stationsOld())
            forgetStations();
        stationsDrawn = stationsNow();
        const style = el("style", undefined, ROSTER_STYLES);
        const shell = el("div", "dc-roster");
        const grid = el("div", "dc-roster-grid");
        const leftCol = el("div");
        leftCol.style.display = "flex";
        leftCol.style.flexDirection = "column";
        leftCol.style.gap = "16px";
        leftCol.appendChild(buildLastImportSection());
        leftCol.appendChild(buildImportSection());
        leftCol.appendChild(buildRosterListSection());
        const rightCol = el("div");
        const card = buildChairsideSection();
        // What was sent stays as it was until its answer is known.
        if (state.pendingCommand) {
            const usable = [
                RETRY[state.pendingCommand.kind],
                "data-roster-send-again",
                "data-roster-check-receipt",
                "data-roster-open-scan",
                ...(state.pendingCommand.kind === "start"
                    ? ["data-roster-confirm"]
                    : []),
            ];
            for (const tag of ["input", "select", "button"])
                for (const node of Array.from(card.querySelectorAll(tag)))
                    if (!usable.some((name) => node.getAttribute(name) !== null))
                        node.disabled = true;
        }
        rightCol.appendChild(card);
        grid.appendChild(leftCol);
        grid.appendChild(rightCol);
        shell.appendChild(grid);
        focusKept(() => root.replaceChildren(style, shell));
        nextOpened();
    }
    const first = state.selectedSessionId;
    if (first && (unanswered.has(first) || openedSupplies.has(first))) {
        state.selectedSessionId = null;
        changeSelection(first);
    }
    Object.assign(state, unansweredFile.get("file"));
    render();
    void refreshAll();
    let waited = operations.readingsWait?.() ?? false;
    const unwatch = operations.watchHere?.(() => {
        const waits = operations.readingsWait?.() ?? false;
        if (waits === waited)
            return;
        const arrived = waited && !waits;
        waited = waits;
        if (arrived) {
            // The reading can have put the water on hold since the last look.
            forgetStations();
            stationsKnown = stationSeq;
            void askStations();
        }
        render();
    });
    const stopLooking = operations.every?.(LOOK_EVERY, () => void lookAgain());
    return () => {
        if (disposed)
            return;
        keepUnanswered();
        stopLooking?.();
        clearTimeout(ending);
        unwatch?.();
        const { preview, previewCsv, previewDate, previewFileName, pendingCommit } = state;
        if (pendingCommit)
            unansweredFile.set("file", {
                preview,
                previewCsv,
                previewDate,
                previewFileName,
                pendingCommit,
                importError: state.importError ?? "No answer came.",
            });
        else
            unansweredFile.delete("file");
        clearTimeout(waiting);
        disposed = true;
        previewSeq += 1;
        loadSeq += 1;
        actionSeq += 1;
        controller.abort();
        root.replaceChildren();
    };
}
