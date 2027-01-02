import { savedHere } from "../offline/offline.js";
import { NO_ROOM } from "../offline/unsaved.js";
import { localDate } from "../roster/roster.js";
import { elapsed } from "../shell/elapsed.js";
import { assets, byName } from "../shell/names.js";
import { createWork } from "../shell/work.js";
import { above, createTyped } from "../shell/typed.js";
import { fromCode, plain, refusal, toCode } from "../shell/words.js";
import { GAPS, READINESS, REFUSALS, REVIEWS } from "./contract.js";
const LOOK_EVERY = 10_000;
// As long as the writer's lease. After that, a hold may exist that nobody saw.
const TRUSTED_FOR = 30_000;
const KITS_EVERY = 60_000;
/** The whole number of a meter in its one spelling, or nothing. */
function meterOf(typed) {
    // The server takes one without hyphens, in braces or as a URN too.
    const digits = typed
        .toLowerCase()
        .replace(/^urn:uuid:/, "")
        .replace(/[{}-]/g, "");
    const parts = /^(.{8})(.{4})(.{4})(.{4})(.{12})$/.exec(digits);
    return parts && /^[0-9a-f]+$/.test(digits) ? parts.slice(1).join("-") : "";
}
export function mountCentre(root, operations) {
    const { can } = operations;
    const work = createWork(root, {
        render: () => render(),
        look: () => look(),
        refusals: REFUSALS,
        me: operations.me,
        createIdempotencyKey: operations.createIdempotencyKey,
    });
    const { view, el, mark, button, input, choice, ownerFields, pick, part } = work;
    const { submit, invalid, moment, result, busy: waiting } = work;
    const now = operations.now ?? (() => Date.now());
    const every = operations.every ??
        ((milliseconds, action) => {
            const timer = setInterval(action, milliseconds);
            return () => clearInterval(timer);
        });
    let turns = 0;
    // Looks up to this one know nothing about what was saved or sent since.
    let doubted = 0;
    let applied = 0;
    let seen = null;
    let problem = null;
    let kits = [];
    // Whoever cannot read them hands over with the saved one, and is told so.
    const picksKit = can("handover.record") && can("session.record_use");
    let kitsRead = false;
    let kitsAge = () => Infinity;
    let kitsAsked = 0;
    let kitsApplied = 0;
    // Without a newer answer, the ones that were read can have been replaced.
    const kitsKnown = () => kitsRead && kitsAge() <= KITS_EVERY + TRUSTED_FOR;
    async function readKits() {
        // A newer revision can come while this page is open.
        if (!picksKit || (kitsRead && kitsAge() < KITS_EVERY))
            return;
        const age = elapsed(now);
        const mine = ++kitsAsked;
        let read = null;
        try {
            read = (await operations.readKits()).kits;
        }
        catch {
            // The next look tries again.
        }
        if (mine < kitsApplied || work.closed())
            return;
        kitsApplied = mine;
        kitsRead = read !== null;
        if (read) {
            kits = read;
            kitsAge = age;
        }
        render();
    }
    const day = {
        date: operations.initialServiceDate ?? localDate(new Date(now())),
        shift: "AM",
    };
    // Until the centre says which day it is, this is the day of the tablet.
    let guessed = operations.initialServiceDate === undefined;
    const reading = { meter: "", value: "", unit: "" };
    // The meter can be of any loop, so a reading names the last stop of each.
    const typed = createTyped(now, () => [...(seen?.loops.values() ?? [])].flatMap((loop) => loop.last_hold_id ?? []));
    const fault = { asset: "", station: "", reason: "", owner: "", due: "" };
    const entries = new Map();
    const outcomes = new Map();
    const releases = new Map();
    let confirming = false;
    const iso = () => new Date(now()).toISOString();
    const clock = (value) => new Date(value).toLocaleString();
    function entered() {
        const name = `${day.date}/${day.shift}`;
        let mine = entries.get(name);
        if (!mine) {
            mine = {
                recipe: "",
                replaces: null,
                present: "",
                needed: "",
                owners: new Map(),
                again: new Set(),
                revision: null,
            };
            entries.set(name, mine);
        }
        return mine;
    }
    const untouched = (mine) => !mine.recipe &&
        !mine.present &&
        !mine.needed &&
        mine.again.size === 0 &&
        [...mine.owners.values()].every((held) => !held.owner && !held.due);
    const shiftName = () => `${day.date}/${day.shift}/${entered().recipe}`;
    const fresh = () => seen !== null &&
        problem === null &&
        seen.turn > doubted &&
        seen.age() <= TRUSTED_FOR;
    // Something may stop a start now, so no earlier look allows one.
    const doubt = () => {
        doubted = turns;
    };
    // Looking.
    // Each thing that can stop a start has a name of its own, so that none hides another.
    const waterStops = (id, readiness, held) => [
        ...(held || readiness === "held" ? [`hold/${id}`] : []),
        ...(held || readiness !== "released" ? [`loop/${id}`] : []),
    ];
    const waterHeld = (loop) => loop.readiness === "held" || loop.holds.length > 0;
    const loopStops = (loop) => waterStops(loop.loop_id, loop.readiness, loop.holds.length > 0);
    const shiftStops = ({ loops }) => loops.flatMap((one) => waterStops(one.loop_id, one.readiness, false));
    const faultStops = (faults) => faults.flatMap((one) => one.station_id ? [`fault/${one.station_id}`] : []);
    const stationStops = (stations) => stations.flatMap((one) => [
        ...(one.readiness === "released" ? [] : [`water/${one.station_id}`]),
        ...(one.readiness === "held" ? [`stop/${one.station_id}`] : []),
        ...(one.out_of_service ? [`fault/${one.station_id}`] : []),
    ]);
    const stopsOf = (one) => new Set([
        ...stationStops(one.stations),
        ...faultStops(one.faults),
        ...[...one.loops.values()].flatMap(loopStops),
        // The water itself says more about a hold than the handover does.
        ...shiftStops({
            loops: (one.shift?.loops ?? []).filter((loop) => !one.loops.has(loop.loop_id)),
        }),
    ]);
    // The last look that had already begun when a stop was seen.
    const stoppedAt = new Map();
    // Of two answers about a hold, the one that the server read later knows who is there.
    const newest = (loop, other) => other &&
        waterHeld(loop) &&
        waterHeld(other) &&
        Date.parse(other.checked_at) > Date.parse(loop.checked_at)
        ? other
        : loop;
    // Holds with their patients, and the last look that had begun when each was read. They
    // stay until a look that began later has its answers.
    const early = new Map();
    // The last look whose handover knew of a stop that its other answers did not have.
    let askedTwice = -1;
    async function look() {
        const turn = ++turns;
        const at = now();
        const age = elapsed(now);
        const name = shiftName();
        const [asked, shift_code, mine] = [day.date, day.shift, entered()];
        let next = null;
        let failed = null;
        let today = null;
        let again = false;
        const stops = new Set();
        // Only what the handover said.
        const told = new Set();
        let news = false;
        // A stop counts as soon as it is read, whatever else is still asked.
        const saw = (found) => {
            for (const one of found) {
                stops.add(one);
                stoppedAt.set(one, turns);
            }
            if (!seen || work.closed())
                return;
            const known = stopsOf(seen);
            if (found.every((one) => known.has(one)))
                return;
            news = true;
            doubted = Math.max(doubted, seen.turn);
            render();
        };
        try {
            const loops = new Map();
            const readWater = async () => {
                if (!can("station.read"))
                    return { stations: [], service_date: undefined };
                const found = await operations.readStations();
                saw(stationStops(found.stations));
                if (can("loop.read"))
                    await Promise.all([...new Set(found.stations.map((station) => station.loop_id))].map(async (loop_id) => {
                        const loop = await operations.readLoop({ loop_id });
                        const shown = early.get(loop_id)?.loop ?? seen?.loops.get(loop_id);
                        if (waterHeld(loop) && !work.closed()) {
                            early.set(loop_id, {
                                loop: newest(loop, shown),
                                turn: turns,
                            });
                            drawBanner();
                        }
                        saw(loopStops(loop));
                        loops.set(loop_id, loop);
                    }));
                return found;
            };
            const readFaults = async () => {
                if (!can("fault.read"))
                    return { faults: [] };
                const found = await operations.readOutages();
                saw(faultStops(found.faults));
                return found;
            };
            const readHandover = async (input) => {
                const found = await operations.readShift(input);
                for (const one of shiftStops(found))
                    told.add(one);
                saw(shiftStops(found));
                return found;
            };
            const [{ stations, service_date }, { faults }, shift] = await Promise.all([
                readWater(),
                readFaults(),
                can("handover.read") && day.date && day.shift
                    ? readHandover({
                        service_date: day.date,
                        shift_code: day.shift,
                        recipe_id: entered().recipe || null,
                    })
                    : null,
            ]);
            today = service_date ?? null;
            // With a kit chosen here, the answer does not say which one a colleague saved.
            let savedKit = shift?.recipe_id ?? null;
            if (shift && mine.recipe && mine.revision !== shift.revision) {
                const saved = await readHandover({
                    service_date: asked,
                    shift_code,
                    recipe_id: null,
                });
                // Another one was saved in between. The next look compares again.
                again = saved.revision !== shift.revision;
                savedKit = saved.recipe_id;
                // It was only the newer revision of a kit that is not the saved one any more.
                if (mine.replaces !== null && mine.replaces !== savedKit) {
                    Object.assign(mine, { recipe: "", replaces: null });
                    again = true;
                }
            }
            next = {
                at,
                age,
                savedKit,
                turn,
                stations: byName(stations, (one) => one.station_id),
                loops,
                faults,
                shift,
                shiftName: name,
            };
        }
        catch (error) {
            failed = refusal(error, REFUSALS) ?? "No connection to the server.";
        }
        if (work.closed())
            return;
        // Looks can be read in another order than they began. Only one that began after a
        // stop was seen can end it.
        const isLate = turn < applied;
        if (next && isLate && news)
            return void look();
        if (next && !isLate) {
            const asked = [
                ...next.stations.flatMap(({ station_id }) => [
                    `water/${station_id}`,
                    `stop/${station_id}`,
                    `fault/${station_id}`,
                ]),
                ...[...next.loops.keys()].flatMap((id) => [`hold/${id}`, `loop/${id}`]),
            ];
            const unsure = asked.some((one) => !stops.has(one) && turn <= (stoppedAt.get(one) ?? 0));
            if (unsure || again)
                return void look();
        }
        // A slow answer never replaces a later one.
        if (isLate)
            return;
        applied = turn;
        if (next) {
            for (const [id, loop] of next.loops) {
                const held = early.get(id);
                next.loops.set(id, held && held.turn >= turn && !waterHeld(loop)
                    ? held.loop
                    : newest(loop, held?.loop ?? seen?.loops.get(id)));
            }
            seen = next;
            for (const [id, held] of early)
                if (held.turn < turn)
                    early.delete(id);
        }
        // The handover was read last, so a stop that only it knows is newer than the rest.
        const own = new Set(next?.stations.flatMap((one) => {
            const loop = next.loops.get(one.loop_id);
            return loop
                ? loopStops(loop)
                : waterStops(one.loop_id, one.readiness, false);
        }));
        const mineToo = new Set(next?.stations.map((one) => one.loop_id));
        const newer = [...told].some((one) => mineToo.has(one.slice(one.indexOf("/") + 1)) && !own.has(one));
        if (newer)
            doubt();
        problem = failed;
        const wrongDay = guessed && today !== null && today !== day.date;
        if (today !== null)
            guessed = false;
        if (wrongDay)
            day.date = today;
        render();
        if (wrongDay)
            return void look();
        if (!newer)
            return;
        const before = askedTwice;
        askedTwice = turn;
        if (before !== turn - 1)
            void look();
    }
    // The clock of the server, and what went by here since somebody asked it. The clock
    // of this tablet can be wrong.
    const late = (loop, check) => seen !== null &&
        check.captured_at !== null &&
        Date.parse(loop.checked_at) + seen.age() - Date.parse(check.captured_at) >
            check.max_age_minutes * 60_000;
    // The server said how long its answer holds without a new release, contact or reading.
    const ended = (one) => seen !== null &&
        one.ready_for_seconds != null &&
        seen.age() > one.ready_for_seconds * 1000;
    const anyLate = (loop) => loop.checks.some((check) => late(loop, check));
    // What stops a new session on this station, or null. The server decides again.
    function blocked(station) {
        if (!fresh() || !seen)
            return "Unknown";
        if (operations.readingsWait?.())
            return "A water reading may wait on this tablet. Whoever took it has to sign in here, send it and settle any problem with it first";
        // Until the answer is here, the server can have less than this page sent.
        if (waiting("reading"))
            return "A water reading is on its way";
        if (waiting("faults") && fault.station === station.station_id)
            return "It is being taken out of service";
        // The faults were read at another moment than the stations.
        if (station.out_of_service ||
            seen.faults.some((one) => one.station_id === station.station_id))
            return "Out of service";
        if (station.readiness !== "released")
            return READINESS[station.readiness];
        const loop = seen.loops.get(station.loop_id);
        if (loop && loop.readiness !== "released")
            return READINESS[loop.readiness];
        if (loop && loop.holds.length > 0)
            return READINESS.held;
        // A reading ends its use between two looks as well.
        if (loop && anyLate(loop))
            return READINESS.stale;
        if (ended(station) || (loop && ended(loop)))
            return READINESS.unknown;
        return null;
    }
    function drawBanner() {
        const held = [
            ...new Map([
                ...(seen?.loops ?? []),
                ...[...early].map(([id, { loop }]) => [id, loop]),
            ]).values(),
        ].filter(waterHeld);
        const known = fresh();
        part("banner", [known, problem, seen === null, held], (card) => {
            if (!seen && !problem) {
                const node = el("p", "dc-work-note", "Looking at the centre…");
                node.setAttribute("role", "status");
                card.appendChild(node);
            }
            else if (!known) {
                const node = el("div", "dc-work-banner dc-work-bad");
                node.setAttribute("role", "alert");
                mark(node, "centre-unknown");
                node.appendChild(el("strong", undefined, problem ??
                    (seen && seen.turn <= doubted
                        ? "Something changed that can stop a start. This page is looking again."
                        : "The last look is too old.")));
                node.appendChild(el("p", undefined, seen
                    ? `Last seen ${clock(seen.at)}. A hold may exist that this page does not know. Do not start anybody from it.`
                    : "Nothing is known about the water loops. Do not start anybody from this page."));
                card.appendChild(node);
            }
            for (const loop of held) {
                const node = el("div", "dc-work-banner dc-work-bad");
                node.setAttribute("role", "alert");
                mark(node, "hold", loop.loop_id);
                node.appendChild(el("strong", undefined, `Water loop ${loop.loop_id} is on hold.`));
                const since = loop.holds.map((hold) => hold.opened_at).sort()[0];
                node.appendChild(el("p", undefined, `${since ? `Since ${clock(since)}. ` : ""}No new session can start on it. Running sessions can be ended. Only a release ends the hold.`));
                drawRunning(node, loop);
                card.appendChild(node);
            }
        });
    }
    // Whom to go to. A hold does not end their treatment, a person decides that.
    function drawRunning(node, loop) {
        if (!loop.running)
            return;
        const list = el("ul", "dc-work-list");
        for (const one of loop.running) {
            const item = el("li", undefined, `Running now: patient ${one.patient_ref}, booking ${one.source_booking_id}, station ${one.station_id}`);
            mark(item, "on-loop", one.source_booking_id);
            list.appendChild(item);
        }
        node.appendChild(loop.running.length
            ? list
            : el("p", undefined, "Nobody is running on this loop."));
    }
    function drawStations() {
        if (!can("station.read"))
            return;
        const rows = (seen?.stations ?? []).map((station) => [station.station_id, station.loop_id, blocked(station)]);
        part("stations", [seen === null, rows], (card) => {
            card.appendChild(el("h2", undefined, "Stations"));
            if (seen && rows.length === 0)
                card.appendChild(el("p", undefined, "This site has no stations."));
            const list = el("ul", "dc-work-list");
            for (const [station, loop, why] of rows) {
                const item = el("li", "dc-work-item");
                mark(item, "station", station);
                const badge = el("span", `dc-work-badge ${why ? "dc-work-bad" : "dc-work-good"}`, why ? `Start blocked: ${why}` : "Can start");
                mark(badge, "start", why ? "blocked" : "allowed");
                item.appendChild(badge);
                item.appendChild(el("div", undefined, `Station ${station}`));
                item.appendChild(el("div", "dc-work-small", `Water loop ${loop}`));
                list.appendChild(item);
            }
            card.appendChild(list);
        });
    }
    // The server judged the water without this reading.
    const readingUnsent = () => waiting("reading") || (operations.readingsWait?.() ?? false);
    function drawLoops() {
        if (!can("loop.read"))
            return;
        const loops = [...(seen?.loops.values() ?? [])];
        const known = fresh();
        const ages = loops.map((loop) => [
            ended(loop),
            ...loop.checks.map((check) => late(loop, check)),
        ]);
        const unsent = readingUnsent();
        // The time of the look changes on every look, and nobody sees it.
        const drawn = loops.map((loop) => ({
            ...loop,
            checked_at: "",
            ready_for_seconds: null,
        }));
        part("loops", [drawn, ages, known, confirming, unsent], (card) => {
            card.appendChild(el("h2", undefined, "Water loops"));
            result(card, "loops");
            for (const loop of loops) {
                const item = el("div", "dc-work-item");
                const old = loop.readiness === "released" &&
                    loop.holds.length === 0 &&
                    anyLate(loop);
                const water = loop.holds.length > 0 ? "held" : loop.readiness;
                const state = !known ||
                    (!old && ended(loop)) ||
                    (unsent && loop.readiness === "released")
                    ? "unknown"
                    : old
                        ? "stale"
                        : water;
                mark(item, "loop", `${loop.loop_id}/${state}`);
                item.appendChild(el("strong", undefined, `${loop.loop_id}: ${READINESS[state]}`));
                if (loop.policy_revision === null)
                    item.appendChild(el("p", undefined, "This site has not approved a release policy."));
                for (const check of loop.checks) {
                    const what = check.value === null || check.captured_at === null
                        ? "No reading yet"
                        : `${plain(check.value)} ${check.reading_unit ?? ""}, read ${clock(check.captured_at)}`;
                    const flaw = check.review
                        ? `Cannot be used, because ${REVIEWS[check.review]}.`
                        : over(check)
                            ? "Above the limit."
                            : late(loop, check)
                                ? "Too old."
                                : "";
                    const line = el("p", undefined, `${fromCode(check.kind)}: ${what}. At most ${plain(check.maximum)} ${check.unit}. ${flaw}`);
                    mark(line, "check", `${check.kind}/${check.value === null ? "missing" : check.review ? "review" : over(check) ? "over" : late(loop, check) ? "old" : "read"}`);
                    item.appendChild(line);
                }
                // The banner names them for a loop on hold.
                if (known && state !== "released" && state !== "held")
                    drawRunning(item, loop);
                if (known && can("loop.release"))
                    drawRelease(item, loop);
                card.appendChild(item);
            }
        });
    }
    const over = (check) => check.value !== null && above(check.value, check.maximum);
    function drawRelease(item, loop) {
        const busy = waiting("loops") || confirming || readingUnsent();
        if (confirming) {
            const node = el("p", undefined, "Confirm it in the window that opened.");
            node.setAttribute("role", "status");
            item.appendChild(node);
        }
        item.appendChild(input("Reason for the release, for example lab check", `release-reason-${loop.loop_id}`, releases.get(loop.loop_id) ?? "", (value) => releases.set(loop.loop_id, value), { disabled: busy, code: true }));
        item.appendChild(button(`Release loop ${loop.loop_id}`, "release", loop.loop_id, () => void decide(loop), busy));
    }
    async function decide(loop) {
        const reason = toCode(releases.get(loop.loop_id) ?? "");
        const readings = loop.checks.flatMap((check) => check.reading_id ?? []);
        if (loop.policy_revision === null) {
            invalid("loops", REFUSALS.policy_missing);
            return;
        }
        if (!readings.length || readings.length < loop.checks.length) {
            invalid("loops", REFUSALS.evidence_incomplete);
            return;
        }
        if (!reason) {
            invalid("loops", "Enter the reason for the release.");
            return;
        }
        if (readingUnsent()) {
            invalid("loops", REFUSALS.readings_unsent);
            return;
        }
        const { loop_id, loop_version: version, policy_revision } = loop;
        confirming = true;
        work.forget("loops");
        // The provider's window opens here, while the click still counts.
        const asked = operations.confirm("loop.release", `loop/${loop_id}`);
        render();
        let proof_id;
        try {
            proof_id = await asked;
        }
        catch {
            if (work.closed())
                return;
            confirming = false;
            invalid("loops", "The second factor was not confirmed. Nothing was sent.");
            return;
        }
        if (work.closed())
            return;
        confirming = false;
        // One can have come in the meantime.
        if (readingUnsent()) {
            invalid("loops", REFUSALS.readings_unsent);
            return;
        }
        // Exactly the readings that were on the screen when the person decided.
        const body = {
            released_at: iso(),
            policy_revision,
            readings,
            proof_id,
            reason,
        };
        void submit("loops", async (key) => {
            await operations.releaseLoop({ loop_id, version, key, body });
            releases.delete(loop_id);
            return `The release of water loop ${loop_id} was accepted. Its state now stands beside it.`;
        });
    }
    // Without names its number is typed, and a part of a number is no meter yet.
    const chosenMeter = () => meterOf(reading.meter);
    function drawReading() {
        if (!can("reading.record"))
            return;
        const busy = waiting("reading");
        const noRoom = !!operations.noRoom?.();
        part("reading", noRoom, (card) => {
            card.appendChild(el("h2", undefined, "Record a reading"));
            result(card, "reading");
            if (noRoom) {
                card.appendChild(el("p", "dc-work-note dc-work-bad", NO_ROOM));
                return;
            }
            const keep = (field) => (value) => {
                if (field === "value")
                    typed.note(value, chosenMeter());
                reading[field] = value.trim();
                if (field !== "meter" || !typed.moved(chosenMeter()))
                    return;
                reading.value = "";
                const node = card.querySelector("[data-field-value]");
                if (node)
                    node.value = "";
            };
            const row = el("div", "dc-work-row");
            row.appendChild(pick("Meter", "from its label", "meter", reading.meter, assets("meter"), keep("meter"), busy));
            for (const [text, name] of [
                ["Value as shown", "value"],
                ["Unit as shown", "unit"],
            ])
                row.appendChild(input(text, name, reading[name], keep(name), { disabled: busy }));
            card.appendChild(row);
            card.appendChild(button("Save reading", "save-reading", "true", saveReading, busy));
        });
    }
    function saveReading() {
        if (!reading.meter || !reading.value || !reading.unit) {
            invalid("reading", "Enter the meter, its value and the unit.");
            return;
        }
        const meter_id = chosenMeter();
        if (!meter_id) {
            invalid("reading", "Enter the whole number of the meter.");
            return;
        }
        const body = {
            meter_id,
            value: reading.value,
            unit: reading.unit,
            ...typed.of(reading.value, meter_id),
        };
        void submit("reading", async (key) => {
            let saved;
            try {
                saved = await operations.recordReading({ key, body });
            }
            catch (error) {
                // Without an answer, the loop may be on hold already.
                if (refusal(error) === null)
                    doubt();
                throw error;
            }
            if (savedHere(saved) || saved.held || saved.review)
                doubt();
            reading.value = "";
            typed.note("");
            if (savedHere(saved))
                return "Saved on this tablet, because no answer came. Whether the server has it, and stopped the loop, is not known until it was sent. If the value is above the limit, stop the loop yourself now.";
            if (saved.held)
                return "Saved. The value is above the limit, so it put the loop on hold.";
            if (saved.review)
                return `Saved, but it cannot be used, because ${REVIEWS[saved.review]}. Read the meter again.`;
            return "Saved. A reading never ends a hold.";
        });
    }
    function drawFaults() {
        if (!can("fault.read"))
            return;
        const faults = seen?.faults ?? [];
        const stations = (seen?.stations ?? []).map((s) => s.station_id);
        const busy = waiting("faults");
        const late = faults.map((found) => Date.parse(found.due_at) < now());
        part("faults", [faults, stations, late], (card) => {
            card.appendChild(el("h2", undefined, "Out of service"));
            result(card, "faults");
            if (seen && faults.length === 0)
                card.appendChild(el("p", undefined, "Nothing is out of service."));
            faults.forEach((found, n) => {
                const item = el("div", "dc-work-item");
                mark(item, "fault", found.fault_id);
                item.appendChild(el("strong", undefined, fromCode(found.reason)));
                item.appendChild(el("p", undefined, `Asset ${found.asset_id}${found.station_id ? `, station ${found.station_id}` : ""}. Owner ${found.owner_id}, due ${clock(found.due_at)}${late[n] ? " (overdue)" : ""}.`));
                if (can("fault.return"))
                    item.appendChild(button("Back in service", "return", found.fault_id, () => {
                        const body = { returned_at: iso() };
                        void submit("faults", async (key) => {
                            await operations.returnAsset({
                                fault_id: found.fault_id,
                                key,
                                body,
                            });
                            return "The return to service was accepted. It released no water loop.";
                        });
                    }, busy));
                card.appendChild(item);
            });
            if (!can("fault.open"))
                return;
            card.appendChild(el("h3", undefined, "Take something out of service"));
            const row = el("div", "dc-work-row");
            row.appendChild(pick("Asset", "from its label", "asset", fault.asset, assets("loop", "machine", "meter", "station"), (value) => {
                fault.asset = value;
            }, busy));
            row.appendChild(choice("Station it stops", "station", fault.station, [["", "None"], ...stations.map((s) => [s, s])], (value) => {
                fault.station = value;
            }, busy));
            row.appendChild(input("What is wrong", "reason", fault.reason, (value) => {
                fault.reason = value;
            }, { disabled: busy, code: true }));
            card.appendChild(row);
            card.appendChild(ownerFields("fault", fault, busy));
            card.appendChild(button("Take out of service", "save-fault", "true", saveFault, busy));
        });
    }
    function saveFault() {
        const reason = toCode(fault.reason);
        const due_at = moment(fault.due);
        if (!fault.asset || !reason || !fault.owner || !due_at) {
            invalid("faults", "Enter the asset, what is wrong, an owner and a due time.");
            return;
        }
        const asset_id = fault.asset;
        const body = {
            observed_at: iso(),
            station_id: fault.station || null,
            reason,
            owner_id: fault.owner,
            due_at,
        };
        void submit("faults", async (key) => {
            try {
                await operations.openOutage({ asset_id, key, body });
            }
            catch (error) {
                // Without an answer, the station may be out of service already.
                if (refusal(error) === null)
                    doubt();
                throw error;
            }
            doubt();
            Object.assign(fault, { asset: "", station: "", reason: "", due: "" });
            return body.station_id
                ? "The fault was accepted. It blocked new sessions on its station."
                : "The fault was accepted. It stopped no station, because none was chosen.";
        });
    }
    // What will be missing once the staff numbers below are saved with the check.
    function missing(shift) {
        const found = shift.gaps.filter((gap) => !gap.startsWith("staff_"));
        const staff = entered();
        const [present, needed] = [staff.present, staff.needed].map((value) => /^\d{1,4}$/.test(value.trim()) ? Number(value) : null);
        if (present === null || needed === null)
            found.push("staff_unknown");
        else if (present < needed)
            found.push("staff_short");
        return found;
    }
    /** What needs an owner from the person who hands over. */
    function unowned(shift, gaps) {
        const { again } = entered();
        const owned = new Set(shift.tasks.filter((t) => t.kind === "gap").map((t) => t.reason));
        return gaps.filter((gap) => !owned.has(gap) || again.has(gap));
    }
    function drawShift() {
        if (!can("handover.read"))
            return;
        const shift = seen?.shiftName === shiftName() ? seen.shift : null;
        const busy = waiting("shift");
        const editable = can("handover.record");
        const shown = shift && { ...shift, as_of: "" };
        const late = (shift?.tasks ?? []).map((t) => Date.parse(t.due_at) < now());
        const gaps = shift ? (editable ? missing(shift) : shift.gaps) : [];
        const mine = entered();
        if (shift && !busy && untouched(mine))
            mine.revision = shift.revision;
        // Entries made for an older handover must not replace a newer one unseen.
        const stale = shift !== null &&
            !busy &&
            editable &&
            (mine.revision === null || mine.revision < shift.revision);
        // The own handover is saved, and the page still shows the one before.
        const saved = shift !== null && (mine.revision ?? 0) > shift.revision;
        const kitId = mine.recipe || shift?.recipe_id || "";
        const listed = kits.some((one) => one.recipe_id === kitId);
        const newerKit = shift?.newer_recipe_id ?? null;
        const kitOpen = kitId !== "" &&
            (newerKit !== null || (picksKit && !(listed && kitsKnown())));
        const shows = [
            [shown, seen?.savedKit, late, gaps, [...mine.again], kits],
            [shiftName(), stale, guessed, saved, kitOpen, kitsKnown()],
        ];
        part("shift", shows, (card) => {
            card.appendChild(el("h2", undefined, "Shift and handover"));
            result(card, "shift");
            const row = el("div", "dc-work-row");
            const change = (field) => (value) => {
                day[field] = value.trim();
                if (field === "date" && day.date)
                    guessed = false;
            };
            const lookAgain = () => {
                work.forget("shift");
                render();
                void look();
            };
            row.appendChild(input("Day", "date", day.date, change("date"), {
                type: "date",
                disabled: busy,
                changed: lookAgain,
            }));
            row.appendChild(input("Shift", "shift", day.shift, change("shift"), {
                disabled: busy,
                changed: lookAgain,
            }));
            if (kits.length > 0)
                row.appendChild(choice("Kit", "recipe", kitId, [
                    // The next handover can replace a saved kit, and not remove it.
                    ...(!mine.recipe && kitId
                        ? []
                        : [["", "Not chosen"]]),
                    ...(kitId && !listed
                        ? [
                            [kitId, "An older revision that is not offered any more"],
                        ].map(([id, text]) => [id, text])
                        : []),
                    ...kits.map((kit) => [
                        kit.recipe_id,
                        `${kit.code}, revision ${kit.revision}`,
                    ]),
                ], (value) => {
                    mine.recipe = value;
                    mine.replaces = null;
                    lookAgain();
                }, busy));
            card.appendChild(row);
            if (!shift) {
                card.appendChild(el("p", undefined, problem ? "Not known." : "Loading…"));
                return;
            }
            card.appendChild(el("p", undefined, `${shift.bookings ?? "Unknown"} bookings. ${shift.revision ? `Handover ${shift.revision} is saved.` : "Not handed over yet."}`));
            const parts = el("ul", "dc-work-list");
            for (const [name, found] of [
                ["Stations", shift.stations],
                ["Kits", shift.kits],
                ["Staff at the last handover", shift.staff],
            ]) {
                const item = el("li", undefined, `${name}: ${found.have ?? "unknown"}, needed: ${found.need ?? "unknown"}`);
                mark(item, "resource", `${name.split(" ")[0]}/${found.status}`);
                parts.appendChild(item);
            }
            card.appendChild(parts);
            if (guessed && editable) {
                const node = el("p", "dc-work-note dc-work-bad", `The centre has not said which day it is. ${day.date} is the day of this tablet. Check it before you hand over.`);
                node.setAttribute("role", "alert");
                card.appendChild(node);
                card.appendChild(button("This is the right day", "day-right", "true", () => {
                    guessed = false;
                    render();
                }));
            }
            if (editable && !picksKit && kitId)
                card.appendChild(el("p", "dc-work-small", "The kit of the last handover stays, in its newest revision. Somebody who records sessions can choose another one."));
            if (editable && kitOpen) {
                const node = el("p", "dc-work-note dc-work-bad", newerKit || kitsKnown()
                    ? "This kit has a newer revision, or is not offered any more. Change it before you hand over."
                    : "The kits could not be read, so nobody knows whether this one still counts. This page tries again.");
                node.setAttribute("role", "alert");
                card.appendChild(node);
                if (newerKit)
                    card.appendChild(button("Use the newer revision of this kit", "newer-kit", newerKit, () => {
                        mine.recipe = newerKit;
                        mine.replaces = kitId;
                        // The list was read before it existed.
                        if (!kits.some((one) => one.recipe_id === newerKit)) {
                            kitsRead = false;
                            void readKits();
                        }
                        lookAgain();
                    }, busy));
            }
            if (editable) {
                const count = el("div", "dc-work-row");
                for (const [text, name] of [
                    ["Staff present", "present"],
                    ["Staff needed", "needed"],
                ])
                    count.appendChild(input(text, name, mine[name], (value) => {
                        mine[name] = value;
                    }, { disabled: busy, changed: render }));
                card.appendChild(count);
            }
            if (editable)
                card.appendChild(el("p", "dc-work-small", `Your person ID is ${operations.me}. Give it to a colleague who names you as an owner.`));
            const free = unowned(shift, gaps);
            for (const gap of gaps) {
                const item = el("div", "dc-work-item");
                const lacking = free.includes(gap);
                mark(item, "gap", `${gap}/${lacking ? "unowned" : "owned"}`);
                item.appendChild(el("strong", undefined, GAPS[gap]));
                if (lacking) {
                    item.appendChild(el("p", "dc-work-bad-text", mine.again.has(gap)
                        ? "It gets another owner when you hand over."
                        : "Nobody owns this yet."));
                    if (editable) {
                        const held = mine.owners.get(gap) ?? { owner: "", due: "" };
                        mine.owners.set(gap, held);
                        item.appendChild(ownerFields(gap, held, busy));
                    }
                }
                if (editable && (!lacking || mine.again.has(gap)))
                    item.appendChild(button(lacking ? "Keep the owner" : "Name another owner", "another-owner", gap, () => {
                        if (!mine.again.delete(gap))
                            mine.again.add(gap);
                        render();
                    }, busy));
                card.appendChild(item);
            }
            if (stale) {
                const kit = kits.find((one) => one.recipe_id === seen?.savedKit);
                const savedKit = kit
                    ? `the kit ${kit.code}, revision ${kit.revision}`
                    : seen?.savedKit
                        ? "a kit that is not in the list"
                        : "no kit";
                const node = el("p", "dc-work-note dc-work-bad", `Somebody saved this shift after you began${kits.length ? `, with ${savedKit}` : ""}. Compare it with your entries before you hand over.`);
                node.setAttribute("role", "alert");
                mark(node, "shift-changed");
                card.appendChild(node);
                card.appendChild(button("My entries still hold", "shift-keep", "true", () => {
                    mine.revision = shift.revision;
                    render();
                }));
            }
            if (editable)
                card.appendChild(button("Hand over", "save-shift", "true", () => saveShift(shift), busy || stale || saved || guessed || kitOpen));
            card.appendChild(el("h3", undefined, "Open tasks"));
            if (shift.tasks.length === 0)
                card.appendChild(el("p", undefined, "No open tasks."));
            shift.tasks.forEach((task, n) => {
                const item = el("div", "dc-work-item");
                mark(item, "task", task.task_id);
                item.appendChild(el("strong", undefined, task.kind === "gap"
                    ? (GAPS[task.reason] ?? fromCode(task.reason))
                    : fromCode(task.reason)));
                item.appendChild(el("p", undefined, `${task.subject_ref ? `About ${task.subject_ref}. ` : ""}Owner ${task.owner_id}, due ${clock(task.due_at)}${late[n] ? " (overdue)" : ""}.`));
                const may = task.kind !== "gap" &&
                    can(task.kind === "clinical"
                        ? "handover.close_clinical"
                        : "handover.close");
                if (may) {
                    item.appendChild(input("What was done", `outcome-${task.task_id}`, outcomes.get(task.task_id) ?? "", (value) => outcomes.set(task.task_id, value), { disabled: busy, code: true }));
                    item.appendChild(button("Close task", "close-task", task.task_id, () => {
                        const outcome = toCode(outcomes.get(task.task_id) ?? "");
                        if (!outcome) {
                            invalid("shift", "Enter what was done.");
                            return;
                        }
                        const body = { closed_at: iso(), outcome };
                        void submit("shift", async (key) => {
                            await operations.closeHandoverTask({
                                task_id: task.task_id,
                                key,
                                body,
                            });
                            return "The task is closed.";
                        });
                    }, busy));
                }
                card.appendChild(item);
            });
        });
    }
    function saveShift(shift) {
        if (!fresh()) {
            invalid("shift", "This page is out of date. Wait until it is connected.");
            return;
        }
        const lacking = unowned(shift, missing(shift));
        const mine = entered();
        if (picksKit && (mine.recipe || shift.recipe_id) && !kitsKnown()) {
            invalid("shift", "The kits are read again first. Wait for them.");
            return;
        }
        const tasks = [];
        for (const gap of lacking) {
            const held = mine.owners.get(gap);
            const due_at = held ? moment(held.due) : null;
            if (!held?.owner || !due_at) {
                invalid("shift", "Everything that is missing needs an owner and a due time.");
                return;
            }
            tasks.push({
                kind: "gap",
                reason: gap,
                owner_id: held.owner,
                due_at,
            });
        }
        const counted = !missing(shift).includes("staff_unknown");
        const target = { service_date: day.date, shift_code: day.shift };
        const body = {
            checked_at: iso(),
            previous_revision: shift.revision,
            recipe_id: mine.recipe || shift.recipe_id,
            staff: counted
                ? { present: Number(mine.present), needed: Number(mine.needed) }
                : null,
            tasks,
        };
        void submit("shift", async (key) => {
            try {
                await operations.recordShiftCheck({ ...target, key, body });
            }
            catch (error) {
                // An owner who left no longer counts. Somebody else has to be named.
                const { detail } = (error ?? {});
                if (detail?.code === "owner_required")
                    for (const gap of detail.fields ?? [])
                        mine.again.add(gap);
                throw error;
            }
            mine.owners.clear();
            mine.again.clear();
            // The answer shows the shift as it is now, and a colleague can have saved it
            // since. These entries belong to the check that this command made.
            mine.revision = body.previous_revision + 1;
            return "Handed over.";
        });
    }
    let waited = false;
    function render() {
        if (work.closed())
            return;
        const waits = operations.readingsWait?.() ?? false;
        const arrived = waited && !waits;
        waited = waits;
        if (arrived) {
            // The reading can have put the water on hold since the last look.
            doubt();
            void look();
        }
        drawBanner();
        drawStations();
        drawLoops();
        drawReading();
        drawFaults();
        drawShift();
        const age = seen ? Math.round(seen.age() / 1000) : null;
        ageLine.textContent = age === null ? "" : `Last look ${age} s ago.`;
    }
    const ageLine = el("p", "dc-work-small");
    mark(ageLine, "age");
    for (const [name, action] of [
        ["banner", null],
        ["stations", "station.read"],
        ["loops", "loop.read"],
        ["reading", "reading.record"],
        ["faults", "fault.read"],
        ["shift", "handover.read"],
    ]) {
        if (action && !can(action))
            continue;
        work.add(name, action ? "dc-work-card" : undefined);
        if (!action)
            view.appendChild(ageLine);
    }
    const stopLooking = every(LOOK_EVERY, () => {
        void look();
        void readKits();
    });
    // Another window can send a reading between two seconds.
    const unwatch = operations.watchHere?.(render);
    const stopTicking = every(1000, render);
    render();
    void look();
    void readKits();
    return () => {
        if (work.closed())
            return;
        stopLooking();
        unwatch?.();
        stopTicking();
        work.close();
    };
}
