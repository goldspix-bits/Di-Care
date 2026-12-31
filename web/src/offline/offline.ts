import type { WorkingCopy } from "../generated/client.ts";
import type { Tablet } from "./tablet.ts";
import type { EntryBody, Looked, Told } from "./types.ts";
import type { UnsavedList } from "./unsaved.ts";

/** Nobody answered, and this tablet knows something newer about the dialyzer. */
export class NotKept extends Error {
  readonly notKept = true;
}
export type SavedHere = { saved_here: true };
export const savedHere = (value: object): value is SavedHere =>
  "saved_here" in value;

// Readings that neither the server nor the store is known to have.
let unsaved: UnsavedList | undefined;
export function useUnsaved(value: UnsavedList | undefined): void {
  unsaved = value;
}

// The tablet's store while a site is selected. Entries belong to whoever opened it.
let tablet: Tablet | undefined;
export function useTablet(value: Tablet | undefined): void {
  tablet = value;
}
// The same store for somebody who saves nothing in it. It only says whether a reading
// of another person waits.
type Watched = Pick<Tablet, "load" | "view">;
let watched: Watched | undefined;
export function watchReadings(value: Watched | undefined): void {
  watched = value;
}
// True while a store opens, or when it did not open. A reading can be in it.
let unread = false;
export function storeUnread(value: boolean): void {
  unread = value;
}
/**
 * False if this address can never keep an entry. It throws if this browser hides
 * its storage, because an entry from before can be in it.
 */
export function canStore(
  page: {
    isSecureContext: boolean;
    indexedDB?: unknown;
    navigator?: { locks?: unknown };
  } = globalThis,
): boolean {
  // Browsers give a key store only to pages with a secure address. Another address
  // has a store of its own.
  if (!page.isSecureContext) return false;
  unread = true;
  if (!page.indexedDB) throw new Error("This browser hides its storage");
  // Two windows could give one dialyzer to two patients.
  if (!page.navigator?.locks) throw new Error("This browser has no locks");
  return true;
}
const watchers = new Set<() => void>();
export function tabletChanged(): void {
  for (const act of watchers) act();
}
/** Calls `act` after each change, until the returned function is called. */
export function watchTablet(act: () => void): () => void {
  watchers.add(act);
  return () => watchers.delete(act);
}
export const waitsFor = (session_id: string): boolean =>
  tablet?.waitsFor(session_id) ?? false;
export const takenHere = (serial: string, session_id: string): boolean =>
  tablet?.takenHere(serial, session_id) ?? false;
export const changedHere = (seen: Looked): boolean =>
  tablet?.changedHere(seen) ?? false;
/** Keeps what the server just said about a dialyzer, for a time without it. */
export async function learn(
  serial: string,
  view: WorkingCopy["serials"][number] | null,
  asked?: number,
): Promise<void> {
  // A full storage must not stop the work that the server has accepted.
  await tablet?.learn(serial, view, asked).catch(() => {});
}
/** The server has a dialyzer on record for this treatment. */
export async function recorded(
  session_id: string,
  uses: { serial: string; use_no: number }[],
): Promise<void> {
  await tablet?.recorded(session_id, uses).catch(() => {});
}
/** The server said when treatments began or ended, on any screen. */
export async function told(sessions: Told[]): Promise<void> {
  await tablet?.told(sessions).catch(() => {});
}
/** The server cannot know of a use that still waits here, so ask this before an end. */
export async function reserveEnd(
  session_id: string,
  at: string,
  key: string,
): Promise<void> {
  try {
    if (unread) throw new Error("The store did not open");
    await tablet?.reserveEnd(session_id, at, key);
  } catch (error) {
    if ((error as { status?: unknown } | null)?.status === 409) throw error;
    throw Object.assign(new Error("Nobody can see what waits here"), {
      status: 409,
      detail: { code: "store_unread" },
    });
  }
}
export async function endRefused(
  session_id: string,
  key: string,
): Promise<void> {
  await tablet?.endRefused(session_id, key).catch(() => {});
}
export const timesOf = (session_id: string) =>
  tablet?.timesOf(session_id) ?? { start: null, end: null };
export const patientOf = (session_id: string): string | null =>
  tablet?.patientOf(session_id) ?? null;
export const dayOf = (moment: string): string | null =>
  tablet?.dayOf(moment) ?? null;
/** How much this window knows now, to compare a later answer with. */
export const markHere = (): number => tablet?.mark() ?? 0;
export const endedHere = (session_id: string): boolean =>
  tablet?.endedHere(session_id) ?? false;

/**
 * Sends one entry, or saves it on this tablet if nobody answers in time.
 * A refusal is an answer, so it is not saved. An ended session is not: the
 * author can sign in again and send it.
 */
export async function sendOrSave<T extends object>(
  key: string,
  body: EntryBody,
  send: (signal: AbortSignal) => Promise<T>,
  signal: AbortSignal,
  patience = 10_000,
  seen?: Looked,
  // The last day on which everything in it may be used.
  until?: string | null,
): Promise<T | SavedHere> {
  // The person may change while this waits.
  const store = tablet;
  const list = body.kind === "reading" ? unsaved : undefined;
  if (body.kind === "reading" && list?.gone(body.request))
    throw Object.assign(new Error("Somebody settled this reading"), {
      status: 409,
      detail: { code: "settled_meanwhile" },
    });
  const before = list?.waits() && list.list().some((one) => one.id === key);
  // This page can be closed before the answer comes. So it is written down first.
  if (body.kind === "reading" && list && !list.begin(key, body.request))
    throw Object.assign(new Error("No room for a reading"), {
      status: 409,
      detail: { code: "no_room" },
    });
  const settled = () => body.kind === "reading" && list?.settled(body.request);
  try {
    const answer = await send(
      AbortSignal.any([signal, AbortSignal.timeout(patience)]),
    );
    settled();
    return answer;
  } catch (error) {
    const { status, detail } = (error ?? {}) as {
      status?: unknown;
      detail?: { code?: unknown } | null;
    };
    // Another page changed the sign-in, so nobody has judged it, as with an ended one.
    const nobody =
      status === 401 ||
      detail?.code === "session_changed" ||
      (body.kind === "reading" &&
        ([408, 425, 429].includes(status as number) ||
          // An earlier try can have arrived, before this person lost the right to it.
          (status === 403 && !!before)));
    if (typeof status === "number" && status < 500 && !nobody) {
      // Only this request was judged, and not another one of the same moment.
      list?.forget(key);
      throw error;
    }
    // Somebody can have settled it while this page was asleep. Then it stays settled.
    const still =
      body.kind === "reading" && list
        ? () => list.renew(body.request)
        : undefined;
    if (still && !still())
      throw new Error("This reading was settled meanwhile");
    let kept = false;
    try {
      kept = (await store?.save(key, body, seen, until, still)) ?? false;
    } catch (refused) {
      // Another page of this tablet was faster. The server did not say no: the
      // request may have arrived.
      if (
        body.kind !== "reading" &&
        (refused as { status?: unknown } | null)?.status === 409
      )
        throw new NotKept();
      // Full or broken storage. The screen must not say that it was saved.
    }
    if (kept) {
      settled();
      return { saved_here: true };
    }
    // Also where nobody set the tablet up. Another screen has to know of it.
    if (body.kind !== "reading") throw error;
    list?.failed(body.request);
    // Whatever the status was, it is no refusal. So the form keeps this number.
    throw status === 401 ? error : new Error("Nobody has judged this reading");
  }
}

/**
 * Asks the server, or this tablet's copy if nobody answers in time.
 * `find` returns nothing if the copy does not know it.
 */
export async function readOrCopy<T>(
  read: (signal: AbortSignal) => Promise<T>,
  find: (copy: WorkingCopy) => T | undefined,
  signal: AbortSignal,
  patience = 5_000,
): Promise<T> {
  const store = tablet;
  try {
    return await read(AbortSignal.any([signal, AbortSignal.timeout(patience)]));
  } catch (error) {
    const { status } = (error ?? {}) as { status?: unknown };
    const copy = store?.copy();
    if ((typeof status === "number" && status < 500) || signal.aborted || !copy)
      throw error;
    const found = find(copy);
    if (found === undefined)
      throw Object.assign(new Error("Not in the copy"), {
        status: 409,
        detail: { code: "not_on_tablet" },
      });
    return found;
  }
}

// Of two looks at the same time, only the one that began later counts. Whoever asked
// for the earlier one waits for it.
let latest: Promise<void> = Promise.resolve();
/** After another page of this browser may have changed the store. */
export function lookIntoStore(): Promise<void> {
  const look: Promise<void> = readStore(() => latest !== look);
  latest = look;
  return look;
}
async function readStore(overtaken: () => boolean): Promise<void> {
  const store = tablet ?? watched;
  // While no store is known here, a start could not ask it.
  if (!store) return;
  const read = await store.load().then(
    () => true,
    () => false,
  );
  if (store !== (tablet ?? watched)) return;
  if (overtaken()) return latest;
  if (unread !== read) return;
  unread = !read;
  tabletChanged();
}

/** True while a reading that is entered here could get lost without a trace. */
export const noRoom = (): boolean => unsaved?.noRoom() ?? false;

/** True while this tablet may have a reading that the server lacks, whoever took it. */
export function readingsWait(): boolean {
  if (unread || unsaved?.waits()) return true;
  const view = (tablet ?? watched)?.view();
  if (!view) return false;
  return (
    view.otherReadings > 0 ||
    view.unreadable > 0 ||
    (view.uncounted ?? 0) > 0 ||
    view.waiting.some((entry) => entry.body.kind === "reading")
  );
}

/** A start or a release may depend on a reading that only this tablet knows. */
export async function sendReadingsFirst(): Promise<void> {
  let before = unsaved?.moves();
  // Another page of this browser can have saved one since.
  await lookIntoStore();
  await unsaved?.send(true).catch(() => {});
  // What stays unsent is seen below, whatever the reason.
  if (readingsWait() && tablet) {
    await tablet.send(true).catch(() => {});
    before = unsaved?.moves();
    await lookIntoStore();
  }
  // Another page can just be moving one from the list into the store. Then the look can
  // have missed it in both. It notes the move first, so the list is read before the note.
  for (let looks = 0; ; looks++) {
    const waits = readingsWait();
    const moves = unsaved?.moves();
    if (!waits && moves === before) return;
    if (waits || looks === 5)
      throw Object.assign(new Error("Unsent readings"), {
        status: 409,
        detail: { code: "readings_unsent" },
      });
    before = moves;
    await lookIntoStore();
  }
}
