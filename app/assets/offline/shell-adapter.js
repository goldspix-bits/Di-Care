import { ApiFailure, apiGet, enrolDevice, enterFromPaper, finishSession, readReceipt, recordReading, syncDevice, } from "../generated/client.js";
import { canStore, lookIntoStore, storeUnread, tabletChanged, useTablet, useUnsaved, watchTablet, watchReadings, } from "./offline.js";
import { mountOutage } from "./outage.js";
import { openShelf } from "./shelf.js";
import { mountStrip } from "./strip.js";
import { createTablet } from "./tablet.js";
import { createUnsaved, mountUnsaved, warnBeforeClosing, } from "./unsaved.js";
const EVERY = 5_000;
export function mountTabletFromShell(place, options) {
    const { context, csrf, can, me } = options;
    const controller = new AbortController();
    const { signal } = controller;
    let tablet;
    let strip;
    let outage;
    const saves = can("device.sync") || can("device.enrol");
    // Whoever sees or decides whether the water is safe has to know of every reading.
    const watches = can("station.read") || can("loop.read");
    const patient = () => AbortSignal.any([signal, AbortSignal.timeout(20_000)]);
    const name = `${context.operator_id}/${context.site_id}/${context.entity_id ?? "site"}`;
    const alarmRoot = document.createElement("div");
    // Everything else, which can also be only a text.
    const root = document.createElement("div");
    place.replaceChildren(alarmRoot, root);
    let alarm;
    let unsaved;
    // One from this tablet goes out through it, so that a stopped tablet proves nothing.
    const throughTablet = async (id, request) => {
        if (await tablet?.save(id, { kind: "reading", request }, undefined, undefined, () => unsaved?.renew(request, "auto") ?? true))
            return;
        throw tablet?.view().stopped
            ? { status: 409, detail: { code: "device_revoked" } }
            : new Error("This tablet cannot store it yet");
    };
    // It works without the store, because the store can be what failed.
    if ((saves || watches || can("reading.record")) && me) {
        const list = createUnsaved({
            name,
            me,
            storage: () => window.localStorage,
            send: ({ id, request, tablet: here }) => here
                ? throughTablet(id, request)
                : recordReading({
                    key: id,
                    body: request,
                    csrf: csrf(),
                    signal: patient(),
                }),
            changed: tabletChanged,
        });
        alarm = mountUnsaved(alarmRoot, {
            unsaved: list,
            me,
            canSettle: can("device.enrol"),
            // Not whoever only releases the water, and records nothing here.
            canSee: saves && can("loop.read"),
        });
        unsaved = list;
        useUnsaved(list);
        warnBeforeClosing(window, list, signal);
        const unwatch = watchTablet(() => alarm?.render());
        signal.addEventListener("abort", unwatch);
        const again = (hurry = false) => {
            if (can("reading.record"))
                void list.send(hurry);
        };
        const timer = window.setInterval(() => {
            again();
            // One that was under way can have got no answer.
            alarm?.render();
            // There can be room for a reading again.
            outage?.render();
        }, EVERY);
        signal.addEventListener("abort", () => window.clearInterval(timer));
        window.addEventListener("online", () => again(true), { signal });
        // Another page of this browser put one there or settled it.
        window.addEventListener("storage", () => tabletChanged(), { signal });
        again(true);
    }
    async function open() {
        if (!canStore()) {
            if (can("device.enrol"))
                root.textContent =
                    "This address cannot save entries offline. Use paper if the connection is lost.";
            return;
        }
        const shelf = await openShelf(`di-care/${name}`);
        if (signal.aborted) {
            shelf.close();
            return;
        }
        const store = createTablet({
            shelf,
            me,
            outage: options.outage,
            stopped: options.stopped,
            changed: () => {
                strip?.render();
                outage?.render();
                tabletChanged();
            },
            free: async () => {
                const { quota, usage } = (await navigator.storage?.estimate?.()) ?? {};
                return quota === undefined ? null : Math.max(0, quota - (usage ?? 0));
            },
            dropCopy: shelf.forget,
            facts: shelf,
            copies: options.openScan && {
                copy: shelf.copy,
                keepCopy: shelf.keepCopy,
                facts: shelf.facts,
                keepFacts: shelf.keepFacts,
                ask: shelf.ask,
                asked: shelf.asked,
                forget: shelf.forget,
                // The first look also registers the proof of a tablet from before.
                fetch: async (device_id) => apiGet(`/api/v1/devices/${encodeURIComponent(device_id)}/copy`, patient(), { "x-device-proof": await shelf.proof() }),
            },
            server: {
                compares: true,
                sync: async (device_id, events) => syncDevice({
                    device_id,
                    csrf: csrf(),
                    body: { events, proof: await shelf.proof() },
                    signal: patient(),
                }),
                own: (key, body) => {
                    const { session_id } = body;
                    const base = { session_id, key, csrf: csrf(), signal: patient() };
                    return body.kind === "paper"
                        ? enterFromPaper({ ...base, body: body.request })
                        : finishSession({
                            ...base,
                            version: body.version,
                            body: body.request,
                        });
                },
                known: async (key) => {
                    try {
                        await readReceipt({ key, signal: patient() });
                        return true;
                    }
                    catch (error) {
                        if (error instanceof ApiFailure && error.status === 404)
                            return false;
                        throw error;
                    }
                },
                enrol: async (device) => {
                    await navigator.storage?.persist?.();
                    const secret = new TextEncoder().encode(await shelf.proof());
                    const hash = await crypto.subtle.digest("SHA-256", secret);
                    return enrolDevice({
                        device_id: device.device_id,
                        key: device.enrol_key,
                        csrf: csrf(),
                        body: {
                            occurred_at: device.enrol_at,
                            key_ref: `browser:${device.device_id}`,
                            proof_hash: [...new Uint8Array(hash)]
                                .map((byte) => byte.toString(16).padStart(2, "0"))
                                .join(""),
                        },
                        signal: patient(),
                    });
                },
            },
        });
        tablet = store;
        shelf.watch(() => void lookIntoStore());
        await store.load();
        if (signal.aborted) {
            store.close();
            return;
        }
        if (saves)
            useTablet(store);
        else
            watchReadings(store);
        // The first look can have missed what another page saved meanwhile. Only a look
        // that begins now, while this page hears of changes, says that nothing waits.
        void lookIntoStore();
        if (!saves) {
            tabletChanged();
            // Its author can be signed in on another page of this browser.
            const timer = window.setInterval(() => void lookIntoStore(), EVERY);
            signal.addEventListener("abort", () => window.clearInterval(timer));
            return;
        }
        const stripRoot = document.createElement("div");
        const outageRoot = document.createElement("div");
        root.replaceChildren(stripRoot, outageRoot);
        if (can("device.sync"))
            outage = mountOutage(outageRoot, { tablet: store, can, me, unsaved });
        strip = mountStrip(stripRoot, {
            tablet: store,
            canSetUp: can("device.enrol"),
            me,
            openScan: options.openScan,
        });
        // Only somebody who may scan gets the copy.
        const work = (hurry = false) => {
            void lookIntoStore().then(() => store.send(hurry));
            if (options.openScan)
                void store.refresh(hurry);
        };
        const timer = window.setInterval(() => work(), EVERY);
        for (const change of ["online", "offline"])
            window.addEventListener(change, () => work(true), { signal });
        signal.addEventListener("abort", () => window.clearInterval(timer));
        work(true);
    }
    // A manager sets the tablet up. The care team saves entries on it.
    if ((saves || watches) && me)
        void open().catch(() => {
            if (!signal.aborted)
                root.textContent =
                    "The offline store of this tablet did not open, so nobody can see whether a water reading waits in it. No session starts and no loop is released here. Load the page again or use another tablet, and use paper if the connection is lost.";
        });
    return () => {
        controller.abort();
        useTablet(undefined);
        useUnsaved(undefined);
        watchReadings(undefined);
        storeUnread(false);
        alarm?.close();
        strip?.close();
        outage?.close();
        tablet?.close();
        place.replaceChildren();
    };
}
