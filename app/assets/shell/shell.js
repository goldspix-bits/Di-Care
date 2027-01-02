import { linkedReport } from "../digest/link.js";
import { apiGet, apiPost, cutOff, readNames, showing, } from "../generated/client.js";
import { dress } from "../places/look.js";
import { keepPage } from "../offline/page.js";
import { withPeople } from "../offline/people.js";
import { openShelf } from "../offline/shelf.js";
import { keepNames } from "./names.js";
import { watchTabs } from "./tabs.js";
import { mountCode, mountUnlock } from "./unlock.js";
import { ownerOf } from "./unanswered.js";
const root = document.querySelector("#app");
if (!root)
    throw new Error("Missing application root");
let csrf = "";
// Somebody works with what the tablet holds. They have no session, but see names.
let outage = false;
/** From now on, this page shows that session, or none. */
function hold(session) {
    csrf = session;
    showing(session, elsewhere);
}
// Another tab changed the person or the place, so nothing here is theirs to see.
// A code that was entered would open the work of whoever was here before.
function elsewhere() {
    if (!csrf && !outage && entering !== generation)
        return;
    forgetLink();
    signedOut("This browser was used in another tab. Sign in again here.");
}
const tabs = watchTabs(elsewhere);
let generation = 0;
// The generation in which somebody began to enter a code.
let entering = -1;
let pending;
let contexts = [];
let places = [];
const nameOf = (context) => places.find((place) => place.operator_id === context.operator_id &&
    place.site_id === context.site_id &&
    (place.entity_id ?? null) === (context.entity_id ?? null));
let expiryTimer;
// The end of a session that the server has not heard of yet.
let unclosed = "";
let watchTimer;
// A tablet that nobody touches locks itself.
const IDLE = 5 * 60_000;
let idleTimer;
let working = false;
function stillHere() {
    window.clearTimeout(idleTimer);
    if (working)
        idleTimer = window.setTimeout(() => logout("Locked, because nobody used it for five minutes."), IDLE);
}
for (const sign of ["pointerdown", "keydown", "input"])
    window.addEventListener(sign, stillHere, { capture: true, passive: true });
let views;
let dispose;
let disposeTablet;
let disposeCode;
// Removes the code of whoever is signed in from this tablet.
let forgetHere;
// Opens the report that the address names, while a site is selected.
let openLinked;
window.addEventListener("hashchange", () => {
    if (linkedReport(location.hash))
        openLinked?.();
});
// The next person starts without the address of the last one.
function forgetLink() {
    history.replaceState(null, "", location.pathname + location.search);
}
export function registerShellViews(value) {
    views = value;
}
function clear() {
    generation++;
    cutOff(false);
    window.clearInterval(watchTimer);
    outage = false;
    working = false;
    window.clearTimeout(idleTimer);
    disposeCode?.();
    disposeCode = undefined;
    dispose?.();
    dispose = undefined;
    disposeTablet?.();
    disposeTablet = undefined;
    openLinked = undefined;
    pending?.abort();
    pending = new AbortController();
    keepNames(null);
    root.replaceChildren();
    return generation;
}
function element(tag, text) {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
}
function button(text, action) {
    const item = element("button", text);
    item.type = "button";
    item.addEventListener("click", action);
    return item;
}
function frame(title, detail) {
    const header = element("header", "DI·CARE   /   OPERATIONS");
    const main = element("main", "");
    main.append(element("h1", title), element("p", detail));
    root.append(header, main);
    return main;
}
function message(text) {
    const status = root.querySelector("[role=status]");
    if (status)
        status.textContent = text;
}
function signedOut(note = linkedReport(location.hash)
    ? "Sign in to open the report."
    : "Sign in with your named account to continue.") {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    const token = clear();
    hold("");
    contexts = [];
    places = [];
    const main = frame("Care starts here", note);
    const quick = element("section", "");
    main.append(quick, button("Sign in", login));
    const status = element("p", "");
    status.setAttribute("role", "status");
    main.append(status);
    // Without an answer, everybody can still sign in.
    void closeEarlier()
        .then(() => apiGet("/api/v1/auth/unlock", pending?.signal))
        .then((people) => {
        if (token !== generation || !people.length)
            return;
        disposeCode = mountUnlock(quick, {
            people,
            begun: () => (entering = token),
            unlock: async (person, code) => {
                const opened = await apiPost("/api/v1/auth/unlock", "", JSON.stringify({ person, code }));
                if (token !== generation) {
                    // Nobody waits for this session any more.
                    unclosed = opened.csrf;
                    await closeEarlier();
                    return;
                }
                hold(opened.csrf);
                tabs.changed();
                void resume(opened.context);
            },
        });
    })
        .catch((error) => {
        if (token === generation && noAnswer(error))
            void offerOutage(quick);
    });
}
const noAnswer = (error) => {
    const status = error?.status;
    return typeof status !== "number" || status >= 500;
};
async function closeEarlier() {
    if (!unclosed)
        return;
    try {
        await apiPost("/api/v1/auth/logout", unclosed);
    }
    catch (error) {
        // The session may have ended by itself in the meantime.
        if (noAnswer(error))
            throw error;
    }
    unclosed = "";
}
/** Is anybody there? It uses no session and changes nothing. */
async function answers() {
    try {
        const found = await fetch("/api/v1/auth/unlock", {
            cache: "no-store",
            signal: AbortSignal.timeout(5_000),
        });
        return found.status < 500;
    }
    catch {
        return false;
    }
}
/** Calls `act` once, when the server answers again. */
function onceBack(act) {
    const token = generation;
    window.clearInterval(watchTimer);
    let asking = false;
    const timer = window.setInterval(() => {
        if (asking)
            return;
        asking = true;
        void answers().then((yes) => {
            asking = false;
            if (!yes || token !== generation)
                return;
            window.clearInterval(timer);
            act();
        });
    }, 5_000);
    watchTimer = timer;
}
/** People who set a code on this tablet can go on with what it holds. */
async function offerOutage(root) {
    const token = generation;
    const kept = (await withPeople((people) => people.list())) ?? [];
    if (token !== generation)
        return;
    onceBack(() => signedOut());
    if (!kept.length)
        return;
    const place = (person) => new Set(kept.map((one) => one.place)).size > 1 ? `, ${person.place}` : "";
    message("No connection. You can go on with your code on this tablet.");
    disposeCode = mountUnlock(root, {
        people: kept.map((person) => ({
            id: person.id,
            name: `${person.name}${place(person)}`,
        })),
        begun: () => (entering = token),
        unlock: async (id, code) => {
            const person = await withPeople((people) => people.open(id, code));
            if (token !== generation)
                return;
            if (!person)
                throw Object.assign(new Error("Wrong code"), { status: 401 });
            // Whoever worked in another tab of this tablet is not the one here now.
            tabs.changed();
            outageWorkspace(person);
        },
    });
}
/** Only what this tablet holds. Nothing is sent before the next sign-in. */
function outageWorkspace(person) {
    clear();
    cutOff(true);
    outage = true;
    working = true;
    stillHere();
    const main = frame("Working without a connection", person.place);
    main.append(element("p", person.name));
    const back = element("section", "");
    const strip = element("section", "");
    strip.setAttribute("aria-label", "This tablet");
    const area = element("section", "");
    main.append(back, strip, area);
    const can = (action) => person.actions[action] === true;
    disposeTablet = views?.mountTablet?.(strip, {
        context: person.context,
        outage: true,
        csrf: () => "",
        can,
        me: person.me,
        openScan: can("session.record_use")
            ? (session) => {
                dispose?.();
                const title = element("h2", `Scan for ${session.source_booking_id}, patient ${session.patient_ref}`);
                title.tabIndex = -1;
                const view = element("div", "");
                area.replaceChildren(title, view);
                const unavailable = async () => {
                    throw new Error("Operation unavailable");
                };
                dispose = views.mountScan(view, {
                    submit: unavailable,
                    receipt: unavailable,
                    csrf: () => "",
                    owner: ownerOf(person.account_id, person.context),
                    sessionId: session.session_id,
                    sessionVersion: session.version,
                });
                title.focus();
            }
            : undefined,
    });
    main.append(button("Lock", () => signedOut()));
    onceBack(() => {
        const note = element("p", "The connection is back. Unlock again to send your entries.");
        note.setAttribute("role", "alert");
        back.replaceChildren(note, button("Unlock and send", () => signedOut()));
    });
}
/** Back to the same place after a short code. */
async function resume(context) {
    const token = clear();
    frame("Loading site", "Checking your access…");
    const load = (path, none) => apiGet(path, pending?.signal).catch(() => none);
    const [found, named] = await Promise.all([
        load("/api/v1/me/contexts", [context]),
        load("/api/v1/me/places", []),
    ]);
    if (token !== generation)
        return;
    contexts = found;
    places = named;
    void workspace(context);
}
/** The number of this tablet at this place, if a manager set it up. */
async function tabletHere(context) {
    if (!globalThis.isSecureContext || !globalThis.indexedDB)
        return null;
    const shelf = await openShelf(`di-care/${context.operator_id}/${context.site_id}/${context.entity_id ?? "site"}`);
    try {
        const device = await shelf.device();
        return device?.enrolled ? device.device_id : null;
    }
    finally {
        shelf.close();
    }
}
function login() {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    const token = clear();
    hold("");
    contexts = [];
    places = [];
    const main = frame("Signing in", "Complete sign in in the secure window.");
    const status = element("p", "Waiting for sign in…");
    status.setAttribute("role", "status");
    main.append(status);
    const popup = window.open("about:blank", "di-care-login", "popup,width=540,height=720");
    if (!popup) {
        signedOut("Sign-in window was blocked. Allow popups and try again.");
        return;
    }
    const form = document.createElement("form");
    form.method = "POST";
    form.action = "/api/v1/auth/login";
    form.target = "di-care-login";
    document.body.append(form);
    form.submit();
    form.remove();
    // It ends the session that this browser had, also if nobody finishes signing in.
    tabs.changed();
    const deadline = Date.now() + 120000;
    const timer = window.setInterval(() => {
        if (token !== generation || popup.closed || Date.now() > deadline) {
            window.clearInterval(timer);
            popup.close();
            if (token === generation)
                signedOut("Sign in did not finish. Please try again.");
            return;
        }
        try {
            if (popup.location.origin !== location.origin ||
                popup.location.pathname !== "/callback")
                return;
            const value = JSON.parse(popup.document.body.textContent || "");
            if (typeof value !== "object" ||
                value === null ||
                !("csrf" in value) ||
                typeof value.csrf !== "string" ||
                !value.csrf)
                throw new Error("Invalid callback");
            window.clearInterval(timer);
            popup.close();
            hold(value.csrf);
            tabs.changed();
            void chooseContext(token);
        }
        catch (error) {
            if (error instanceof DOMException && error.name === "SecurityError")
                return;
            window.clearInterval(timer);
            popup.close();
            signedOut("Sign in could not be verified. Please try again.");
        }
    }, 150);
}
async function chooseContext(previous) {
    try {
        const loaded = await apiGet("/api/v1/me/contexts", pending?.signal);
        if (previous !== generation)
            return;
        contexts = loaded;
        // A person can choose by ID as well, so the names never hold anybody up.
        places = await apiGet("/api/v1/me/places", pending?.signal).catch(() => []);
        if (previous !== generation)
            return;
        selectScreen();
    }
    catch {
        if (previous === generation)
            signedOut("Unable to load your sites. Please sign in again.");
    }
}
function selectScreen() {
    const token = clear();
    const main = frame("Choose a site", linkedReport(location.hash)
        ? "Select the site and entity of the report."
        : "Select the site and entity for this session.");
    const list = element("div", "");
    list.className = "choices";
    let selecting = false;
    const inOrder = [...contexts].sort((a, b) => (nameOf(a)?.place_name ?? "").localeCompare(nameOf(b)?.place_name ?? ""));
    for (const context of inOrder) {
        const named = nameOf(context);
        const choice = button(named?.place_name
            ? `${named.place_name} · Site ${named.site_code}${named.entity_code ? ` · Entity ${named.entity_code}` : ""}`
            : `Site ${context.site_id} · Operator ${context.operator_id} · Entity ${context.entity_id ?? "Site only"}`, () => {
            if (selecting)
                return;
            selecting = true;
            for (const item of Array.from(list.querySelectorAll("button")))
                item.disabled = true;
            void apiPost("/api/v1/me/context", csrf, JSON.stringify(context), "application/json", pending?.signal)
                .then((result) => {
                if (token !== generation)
                    return;
                hold(result.csrf);
                tabs.changed();
                void workspace(context);
            })
                .catch(() => {
                if (token === generation) {
                    selecting = false;
                    for (const item of Array.from(list.querySelectorAll("button")))
                        item.disabled = false;
                    message("Could not select this site. Try again.");
                }
            });
        });
        list.append(choice);
    }
    if (!contexts.length)
        list.append(element("p", "No sites are assigned to this account."));
    main.append(list, button("Sign out", () => {
        forgetLink();
        logout();
    }));
    const status = element("p", "");
    status.setAttribute("role", "status");
    main.append(status);
}
async function workspace(context) {
    const token = clear();
    frame("Loading site", "Checking your access…");
    const query = new URLSearchParams({ operator_id: context.operator_id });
    if (context.entity_id)
        query.set("entity_id", context.entity_id);
    try {
        const profile = await apiGet("/api/v1/me", pending?.signal);
        if (token !== generation)
            return;
        window.clearTimeout(expiryTimer);
        const expire = () => {
            const remaining = profile.expires_at * 1000 - Date.now();
            if (remaining <= 0)
                signedOut("Your session expired. Sign in again.");
            else
                expiryTimer = window.setTimeout(expire, Math.min(remaining, 2147483647));
        };
        expire();
        if (token !== generation)
            return;
        const site = await apiGet(`/api/v1/sites/${encodeURIComponent(context.site_id)}?${query}`, pending?.signal);
        // Without names, the screens show the numbers.
        const names = await readNames({ signal: pending?.signal }).catch(() => null);
        if (token !== generation)
            return;
        const workToken = clear();
        keepNames(names);
        const who = profile.name ??
            names?.people.find((one) => one.person_id === profile.person_id)?.name;
        working = true;
        stillHere();
        const named = nameOf(context);
        const main = frame("Your workspace", named?.place_name
            ? `${named.place_name} · Site ${site.local_key}`
            : `Site ${site.local_key}`);
        const header = root.querySelector("header");
        if (header && named?.brand_name && named.colour)
            dress(header, {
                brand_name: named.brand_name,
                colour: named.colour,
                logo: named.logo,
            });
        main.append(element("p", `${who ? `${who} · ` : ""}Account ID: ${profile.account_id} · Session expires: ${new Date(profile.expires_at * 1000).toLocaleString()}`));
        const area = element("section", "");
        const tabs = element("nav", "");
        tabs.setAttribute("aria-label", "Work");
        const strip = element("section", "");
        strip.setAttribute("aria-label", "This tablet");
        main.append(strip, tabs, area);
        const kept = {
            name: profile.name ?? "",
            context,
            place: named?.place_name
                ? `${named.place_name} · Site ${site.local_key}`
                : `Site ${site.local_key}`,
            account_id: profile.account_id,
            me: profile.person_id ?? "",
            actions: profile.actions,
        };
        forgetHere = () => withPeople((people) => people.forget(context, profile.account_id));
        void withPeople((people) => profile.actions["device.sync"] === true
            ? people.update(kept)
            : people.forget(context, profile.account_id)).catch(() => { });
        if (profile.actions["device.sync"] === true)
            void tabletHere(context)
                .then((device_id) => {
                if (!device_id || workToken !== generation)
                    return;
                void keepPage().catch(() => { });
                const codeCsrf = csrf;
                const place = element("section", "");
                place.setAttribute("aria-label", "Code for this tablet");
                area.after(place);
                disposeCode = mountCode(place, {
                    name: profile.name ?? null,
                    setCode: async (name, code) => {
                        await apiPost("/api/v1/auth/unlock-code", codeCsrf, JSON.stringify({ device_id, name, code }));
                        await withPeople((people) => people.remember({ ...kept, name }, code));
                    },
                });
            })
                .catch(() => { });
        const tabletCsrf = csrf;
        let scanFromTablet;
        disposeTablet = views?.mountTablet?.(strip, {
            context,
            csrf: () => tabletCsrf,
            can: (action) => profile.actions[action] === true,
            me: profile.person_id ?? "",
            stopped: () => void withPeople((people) => people.forgetPlace(context)).catch(() => { }),
            openScan: profile.actions["session.record_use"] === true
                ? (session) => scanFromTablet?.({
                    ...session,
                    label: `${session.source_booking_id}, patient ${session.patient_ref}`,
                })
                : undefined,
        });
        if (views &&
            (profile.actions["roster.preview"] === true ||
                profile.actions["roster.read"] === true)) {
            const openRoster = (selected) => {
                dispose?.();
                area.replaceChildren();
                const viewGeneration = generation;
                const viewController = new AbortController();
                const viewCsrf = csrf;
                let active = true;
                const invalid = () => !active || viewGeneration !== generation;
                const disposed = () => new DOMException("View disposed", "AbortError");
                const unavailable = async () => {
                    throw new Error("Operation unavailable");
                };
                const unmount = views.mountRoster(area, {
                    preview: async (csv) => {
                        if (invalid())
                            throw disposed();
                        try {
                            const result = await apiPost("/api/v1/rosters/preview", viewCsrf, csv, "text/csv", viewController.signal);
                            if (invalid())
                                throw disposed();
                            return result;
                        }
                        catch (error) {
                            if (invalid())
                                throw disposed();
                            throw error;
                        }
                    },
                    commit: unavailable,
                    start: unavailable,
                    outcome: unavailable,
                    csrf: () => (invalid() ? "" : viewCsrf),
                    owner: ownerOf(profile.account_id, context),
                    selected,
                    openScan: profile.actions["session.record_use"] === true
                        ? (session) => {
                            if (!invalid())
                                openScan(session);
                        }
                        : undefined,
                });
                dispose = () => {
                    active = false;
                    viewController.abort();
                    unmount();
                };
            };
            const openScan = (session) => {
                dispose?.();
                const viewGeneration = generation;
                const viewCsrf = csrf;
                let active = true;
                const unavailable = async () => {
                    throw new Error("Operation unavailable");
                };
                const title = element("h2", `Scan for ${session.label}`);
                title.tabIndex = -1;
                const view = element("div", "");
                area.replaceChildren(button("Back to roster", () => openRoster(session)), title, view);
                const unmount = views.mountScan(view, {
                    submit: unavailable,
                    receipt: unavailable,
                    csrf: () => (active && viewGeneration === generation ? viewCsrf : ""),
                    owner: ownerOf(profile.account_id, context),
                    sessionId: session.session_id,
                    sessionVersion: session.version,
                    ended: session.ended ?? false,
                    ...(session.serial ? { serial: session.serial } : {}),
                });
                dispose = () => {
                    active = false;
                    unmount();
                };
                title.focus();
            };
            scanFromTablet = openScan;
            tabs.append(button("Roster", () => openRoster()));
        }
        const opened = new Map();
        // Opens one view in place of the current one. Its token ends with it.
        const tab = (label, mount) => {
            const show = () => {
                dispose?.();
                area.replaceChildren();
                const viewGeneration = generation;
                const viewCsrf = csrf;
                let active = true;
                const unmount = mount(area, () => active && viewGeneration === generation ? viewCsrf : "");
                dispose = () => {
                    active = false;
                    unmount();
                };
            };
            tabs.append(button(label, show));
            opened.set(label, show);
            return show;
        };
        const can = (action) => profile.actions[action] === true;
        const me = profile.person_id ?? "";
        const workTab = (label, mount) => mount &&
            tab(label, (view, token) => mount(view, {
                csrf: token,
                can,
                me,
                openView: (name) => {
                    const open = opened.get(name);
                    open?.();
                    return open !== undefined;
                },
                ...(can("session.record_use") && scanFromTablet
                    ? { openScan: scanFromTablet }
                    : {}),
            }));
        const mountBilling = views?.mountBilling;
        if (can("loop.read") || can("handover.read"))
            workTab("Centre", views?.mountCentre);
        if (can("assist.photo.read"))
            workTab("Photos", views?.mountPhotos);
        if (can("assist.phone.manage"))
            workTab("Phones", views?.mountPhones);
        if (can("roster.walk_in"))
            workTab("Walk-ins", views?.mountWalkIns);
        if (can("downtime.read"))
            workTab("Paper sheets", views?.mountPaper);
        if (can("followup.read"))
            workTab("Follow-up", views?.mountFollowUps);
        if (can("variance.read"))
            workTab("Stock", views?.mountCounts);
        if (can("stock.transfer") || can("stock.hold"))
            workTab("Stock moves", views?.mountMoves);
        if (can("reuse.read"))
            workTab("Dialyzers", views?.mountReuse);
        if (can("stock.receive")) {
            workTab("Deliveries", views?.mountReceiving);
            workTab("Labels and returns", views?.mountWarehouse);
        }
        if (can("stock.opening.read"))
            workTab("Opening stock", views?.mountOpening);
        if (can("audit.search"))
            workTab("Audit", views?.mountAudit);
        if (can("network.read")) {
            workTab("CEO view", views?.mountExecutive);
            workTab("All centres", views?.mountNetwork);
            workTab("One centre", views?.mountOneCentre);
            workTab("Finance", views?.mountFinance);
            workTab("Patients and journey", views?.mountJourney);
            workTab("Clinical and workforce", views?.mountClinical);
            workTab("Stock and machines", views?.mountSupply);
            workTab("Strategy and gaps", views?.mountGaps);
            workTab("KPI library", views?.mountLibrary);
            workTab("Benchmarks", views?.mountBenchmarks);
        }
        if (can("access.read"))
            workTab("People", views?.mountPeople);
        if (can("place.read"))
            workTab("Setup", views?.mountPlaces);
        if (mountBilling && can("finance.review.read"))
            tab("Billing", (view, token) => mountBilling(view, {
                csrf: token,
                canCompare: can("finance.compare"),
            }));
        if (can("finance.invoice.import"))
            workTab("Invoices", views?.mountInvoices);
        if (can("finance.expense.read"))
            workTab("Expenses", views?.mountExpenses);
        if (can("finance.scheme.read"))
            workTab("Scheme files", views?.mountScheme);
        if (can("finance.rehearse"))
            workTab("Exercises", views?.mountRehearsal);
        if (can("finance.rate.read"))
            workTab("Rates", views?.mountRates);
        if (can("hardware.read"))
            workTab("Devices", views?.mountHardware);
        if (can("device.revoke"))
            workTab("Tablets", views?.mountTablets);
        if (can("digest.read"))
            openLinked = workTab("Weekly report", views?.mountDigests);
        if (can("monthly.read"))
            workTab("Monthly totals", views?.mountMonthly);
        if (can("assist.camera.read"))
            workTab("Camera trial", views?.mountCameras);
        if (can("assist.ask"))
            workTab("Questions", views?.mountQuestions);
        if (linkedReport(location.hash))
            openLinked?.();
        main.append(element("p", "Your site is selected."));
        main.append(button("Change site", selectScreen), button("Switch user", () => {
            forgetLink();
            login();
        }), button("Lock", () => logout()), button("Sign out", () => {
            forgetLink();
            // Whoever signs out leaves no code behind on this tablet.
            const leaving = generation;
            void forgetHere?.().catch(() => { });
            void apiPost("/api/v1/auth/unlock-code/forget", csrf)
                .catch(() => { })
                .then(() => {
                if (leaving === generation)
                    logout();
            });
        }));
    }
    catch {
        if (token === generation) {
            hold("");
            signedOut("Your session could not be verified. Sign in again.");
        }
    }
}
function logout(note = "Session closed. Sign in to continue.") {
    window.clearTimeout(expiryTimer);
    expiryTimer = undefined;
    const prior = csrf;
    const token = clear();
    hold("");
    contexts = [];
    places = [];
    frame("Closing session", "Please wait while your session is closed.");
    if (!prior) {
        signedOut(note);
        return;
    }
    void apiPost("/api/v1/auth/logout", prior)
        .then(() => {
        tabs.changed();
        if (token === generation)
            signedOut(note);
    })
        .catch(async (error) => {
        const kept = noAnswer(error)
            ? await withPeople((people) => people.list()).catch(() => null)
            : null;
        if (token !== generation)
            return;
        if (kept?.length) {
            // The next person gets a page that cannot use this session.
            unclosed = prior;
            signedOut(note);
        }
        else {
            clear();
            frame("Session could not be closed", "Close this browser before signing in again.");
        }
    });
}
signedOut();
