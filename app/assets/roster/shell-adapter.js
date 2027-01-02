import { checkDialyzer, commitRoster, findLots, finishSession, readBookingHistory, readReceipt, readRoster, readSerial, readStations, recordUndelivered, startSession, } from "../generated/client.js";
import { endRefused, readingsWait, reserveEnd, sendReadingsFirst, told, watchTablet, } from "../offline/offline.js";
import { parseScopedPreview } from "./contract.js";
import { judged, unansweredOf } from "../shell/unanswered.js";
import { mountRoster, } from "./roster.js";
export function mountRosterFromShell(root, operations) {
    const controller = new AbortController();
    const getCsrf = () => operations.csrf?.() ?? "";
    // A connection that hangs must not hold a screen. A lost answer can be asked again.
    const within = (seconds) => AbortSignal.any([controller.signal, AbortSignal.timeout(seconds * 1000)]);
    const { openScan, selected } = operations;
    const unmount = mountRoster(root, {
        unanswered: unansweredOf("roster", operations.owner),
        unansweredFile: unansweredOf("roster-file", operations.owner),
        openedSupplies: unansweredOf("roster-opened", operations.owner),
        readingsWait,
        watchHere: watchTablet,
        every: (milliseconds, action) => {
            const timer = setInterval(action, milliseconds);
            return () => clearInterval(timer);
        },
        initialServiceDate: selected?.service_date,
        initialSessionId: selected?.session_id,
        openScan: openScan
            ? (session) => openScan({
                session_id: session.session_id,
                version: session.version,
                service_date: session.service_date,
                ended: session.state !== "started",
                label: `${session.source_booking_id} · ${session.patient_ref}`,
            })
            : undefined,
        preview: async ({ content }) => {
            const raw = await operations.preview(content);
            return parseScopedPreview(raw);
        },
        commit: ({ source_date, occurred_at, key, checksum, body }) => commitRoster({
            source_date,
            occurred_at,
            key,
            checksum,
            csrf: getCsrf(),
            body,
            signal: within(30),
        }),
        readRoster: async ({ service_date, cursor, limit }) => {
            const page = await readRoster({
                service_date,
                cursor,
                limit,
                signal: within(15),
            });
            await told(page.sessions);
            return page;
        },
        readStations: () => readStations({ signal: within(15) }),
        readHistory: (input) => readBookingHistory({ ...input, signal: within(15) }),
        checkDialyzer: (input) => checkDialyzer({ ...input, signal: within(15) }),
        start: async ({ session_id, key, version, body }) => {
            await sendReadingsFirst();
            const found = await startSession({
                session_id,
                key,
                version,
                csrf: getCsrf(),
                body,
                signal: within(30),
            });
            await told([found.session]);
            return found;
        },
        finish: async ({ session_id, key, version, body }) => {
            await reserveEnd(session_id, body.occurred_at, key);
            const found = await finishSession({
                session_id,
                key,
                version,
                csrf: getCsrf(),
                body,
                signal: within(30),
            }).catch(async (error) => {
                if (judged(error))
                    await endRefused(session_id, key);
                throw error;
            });
            await told([found.session]);
            return found;
        },
        closeUndelivered: ({ booking_id, key, version, body }) => recordUndelivered({
            booking_id,
            key,
            version,
            csrf: getCsrf(),
            body,
            signal: within(30),
        }),
        readReceipt: ({ key }) => readReceipt({ key, signal: within(15) }),
        readSerial: ({ serial }) => readSerial({ serial, signal: within(15) }),
        findLots: ({ code }) => findLots({ code, signal: within(15) }),
    });
    return () => {
        controller.abort();
        unmount();
    };
}
