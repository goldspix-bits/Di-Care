import type { WorkingCopy } from "../generated/client.ts";
import type {
  Copies,
  Correction,
  Device,
  Entry,
  EntryBody,
  KeptCopy,
  Looked,
  OwnBody,
  Seen,
  Server,
  Shelf,
  Sealed,
  SyncBody,
  TabletView,
  Told,
} from "./types.ts";

const MOST = 50; // As the server allows in one request.
const FIRST_WAIT = 10_000;
const LONGEST_WAIT = 300_000;
const COPY_EVERY = 300_000;
const COPY_AGAIN = 15_000;
// As long as an outage is planned for. After that, only paper is safe.
export const COPY_LIVES = 72 * 3_600_000;
// Of what outlives the list. It is more than some days of a centre.
const MOST_KEPT = 1000;
// The end of a treatment that the server has, while the copy still calls it running.
const TAKEN = "accepted";
// The server refused it, and its author has seen that. Somebody else can have ended it.
const SEEN = "seen";
// It went out once, so the server can have decided about it.
const SENT = "sent";
// The server does not know this tablet, or not any more, or not for this person.
const STOPPED = [403, 404, 409];
// A manager stopped it. That is final.
const REVOKED = "device_revoked";

/** A reading that did not fit into the storage of this tablet. */
export type Unsaved = {
  me: string;
  device_id: string;
  body: Extract<EntryBody, { kind: "reading" }>;
};
export type TabletOptions = {
  // Outlives the sign-in, so that the next person on this page is stopped as well.
  unsaved?: Map<string, Unsaved>;
  shelf: Shelf;
  server: Server;
  copies?: Copies;
  // Removes the copy for whoever may not read it.
  dropCopy?: () => Promise<void>;
  // What was learned, also for whoever gets no copy, to see if it can be read.
  facts?: Pick<Copies, "facts" | "keepFacts">;
  // The person who is signed in. Only this person's entries are shown and sent.
  me: string;
  changed: () => void;
  // The server says that this tablet or person may not go on here.
  stopped?: () => void;
  now?: () => number;
  // Opened without a connection, so nothing is sent until the next sign-in.
  outage?: boolean;
  // Free storage in bytes, or null if nobody knows.
  free?: () => Promise<number | null>;
  createId?: () => string;
  // Runs the work unless another tab of this tablet is sending.
  alone?: (name: string, work: () => Promise<void>) => Promise<void>;
};
export type Tablet = ReturnType<typeof createTablet>;

const status = (error: unknown): number => {
  const found = (error as { status?: unknown } | null)?.status;
  return typeof found === "number" ? found : 0;
};

const synced = (entry: Seen): entry is Seen & { body: SyncBody } =>
  entry.body.kind === "use" || entry.body.kind === "reading";

// Without locks there is one page only, as in a test. A browser without them keeps
// nothing, see canStore.
let line: Promise<unknown> = Promise.resolve();
/** One after the other, in all pages of this browser. */
function inTurn<T>(name: string, work: () => Promise<T>): Promise<T> {
  const locks = globalThis.navigator?.locks;
  if (locks) return locks.request(name, work) as Promise<T>;
  const turn = line.then(work);
  line = turn.catch(() => {});
  return turn;
}
type Change = (from: KeptCopy, turn: number) => KeptCopy | null;
const NO_LIST: KeptCopy = {
  none: true,
  taken_at: "",
  complete: false,
  sessions: [],
  kits: [],
  serials: [],
  lots: [],
};
type Dialyzer = WorkingCopy["serials"][number];
const alike = (one: Dialyzer | null, other: Dialyzer): boolean =>
  one !== null &&
  one.version === other.version &&
  one.state === other.state &&
  one.in_use === other.in_use;
const usable = ({ state, in_use }: Dialyzer): boolean =>
  state === "AVAILABLE" && !in_use;
// This language writes a day as the server does.
const dayIn = (timeZone: string, moment: string): string =>
  new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(moment));
const refusal = (code: string, field = "serial"): Error =>
  Object.assign(new Error(code), {
    status: 409,
    detail: { code, fields: [field] },
  });

export const same = (one: string, other: string): boolean =>
  one.trim().toUpperCase() === other.trim().toUpperCase();

const sameReading = (one: Unsaved["body"], other: Unsaved["body"]): boolean =>
  one.request.meter_id === other.request.meter_id &&
  one.request.value === other.request.value &&
  one.request.captured_at === other.request.captured_at;

/**
 * Entries that this tablet keeps until the server has settled them.
 *
 * Each one is saved under the key of its first request. So the server can tell
 * that it is the same entry, even if that request arrived and its answer did not.
 */
export function createTablet(options: TabletOptions) {
  const { shelf, server, copies, me, changed } = options;
  const now = options.now ?? Date.now;
  const createId = options.createId ?? (() => crypto.randomUUID());
  const alone =
    options.alone ??
    ((name, work) =>
      navigator.locks.request(name, { ifAvailable: true }, async (lock) => {
        if (lock) await work();
      }));
  const { subtle } = globalThis.crypto;
  let device: Device | null = null;
  let entries: Seen[] = [];
  let unreadable: string[] = [];
  const unsaved = options.unsaved ?? new Map<string, Unsaved>();
  const unsavedHere = () =>
    [...unsaved].filter(([, one]) => one.device_id === device?.device_id);
  let looks = 0;
  let shown = 0;
  let reached = !options.outage;
  let refused: string | null = null;
  let failures = 0;
  let next = 0;
  let sending: Promise<void> | null = null;
  let closed = false;
  let copy: KeptCopy | null = null;
  // The same, or what was learned while there is no list.
  let kept: KeptCopy | null = null;
  // What was learned here and could not be written. It comes on top of whatever the
  // storage has, and until then there is no list.
  let missed: { change: Change; turn: number }[] = [];
  // What was learned is there, but this key cannot open it. An end can be in it.
  let factsLost = false;
  let stoppedHere = false;
  let copyDue = 0;
  let copying: Promise<void> | null = null;
  let free: number | null = null;
  // Treatments whose end was entered here. The copy can still call them running.
  let over = new Set<string>();
  // When they ended.
  let ends = new Map<string, string>();
  // When those from paper began.
  let starts = new Map<string, string>();
  // The same, or the server refused that end.
  let perhapsOver = new Set<string>();

  // Ties the content to this tablet and this entry.
  const label = (event_id: string) =>
    new TextEncoder().encode(`${device!.device_id}/${event_id}`);

  async function seal(name: string, value: unknown) {
    const iv = globalThis.crypto.getRandomValues(new Uint8Array(12));
    const data = await subtle.encrypt(
      { name: "AES-GCM", iv, additionalData: label(name) },
      device!.key,
      new TextEncoder().encode(JSON.stringify(value)),
    );
    return { iv, data };
  }
  const copyTurn = <T>(work: () => Promise<T>): Promise<T> =>
    inTurn(`di-care-copy-${device?.device_id}`, work);
  function hold(found: KeptCopy | null): void {
    kept = found;
    copy = found?.none ? null : found;
  }
  /** Null if there is nothing, or if nobody can read it. */
  async function open(name: string, sealed: Sealed | null) {
    if (!sealed) return null;
    try {
      const plain = await subtle.decrypt(
        { name: "AES-GCM", iv: sealed.iv, additionalData: label(name) },
        device!.key,
        sealed.data,
      );
      return JSON.parse(new TextDecoder().decode(plain)) as KeptCopy;
    } catch {
      return null;
    }
  }
  /**
   * What was learned, without the list. It names no patient, and no clock says that it
   * is over: an end that was sent can still arrive.
   */
  const bare = (from: KeptCopy | null = kept): KeptCopy => ({
    ...NO_LIST,
    taken_at: new Date(now()).toISOString(),
    corrected: from?.corrected ?? [],
    used: from?.used ?? [],
    told: from?.told ?? [],
    kept_at: from?.kept_at ?? 0,
    turn: from?.turn ?? 0,
  });
  /**
   * The list and what was learned since are kept apart, so that the second stays when
   * the first has to go. They belong together if both have the same `kept_at`.
   *
   * Tells whether the storage has a list that does not count any more. Only work that
   * has its turn calls this, because it replaces what this window knows.
   */
  async function loadCopy(): Promise<boolean> {
    const source = copies ?? options.facts;
    const sealed = {
      list: (device && (await copies?.copy())) || null,
      facts: (device && (await source?.facts())) || null,
    };
    const list = await open("copy", sealed.list);
    const learned = await open("facts", sealed.facts);
    factsLost = !!sealed.facts && !learned;
    if (!copies) return false;
    // An earlier version kept both in one.
    const facts = learned ?? (factsLost ? null : list);
    const listed =
      !!list &&
      !device?.stopped &&
      !!facts &&
      !facts.none &&
      list.kept_at === facts.kept_at &&
      now() - Date.parse(list.taken_at) < COPY_LIVES;
    // Until here, somebody may still use the one from before.
    if (listed) {
      const { corrected = [], used, told, turn } = facts;
      const plain = { ...list, corrected: [] };
      hold({ ...correct(plain, corrected), used, told, turn });
    } else if (!facts || facts.none) hold(facts);
    else {
      // The list is gone, and with it whatever somebody looked up in it.
      const turn = (facts.turn ?? 0) + 1;
      hold({ ...bare(facts), corrected: [], kept_at: turn, turn });
    }
    if (missed.length) {
      // That list lacks something. Whoever looked before it was missed looks again.
      const first = missed[0]!.turn;
      const { kept_at = 0, ...others } = bare();
      hold({
        ...others,
        kept_at: Math.max(kept_at, first),
        turn: Math.max(mark(), first),
      });
      for (const { change, turn } of missed) {
        const found = change(kept!, turn);
        if (found) hold({ ...found, turn: Math.max(mark(), turn) });
      }
    }
    return !!sealed.list && !listed;
  }
  /** Writes what was learned. The list only comes from the server. */
  async function keep(): Promise<void> {
    const facts = kept && { ...bare(), none: kept.none };
    if (!copy) await copies!.keepCopy(null);
    // It stays until a manager has seen it.
    if (factsLost) throw new Error("What was learned cannot be read");
    await copies!.keepFacts(facts && (await seal("facts", facts)));
    missed = [];
  }
  async function tidy(): Promise<void> {
    if (await loadCopy()) await keep().catch(() => {});
  }
  /** The server says that this tablet may not have a list, or was stopped for good. */
  async function stop(revoked: boolean): Promise<void> {
    options.stopped?.();
    // From now on nothing new is saved. This window knows it in any case.
    if (revoked) stoppedHere = true;
    try {
      await dropList();
    } finally {
      if (revoked) await shelf.stopped?.();
      await load();
    }
  }
  async function thisDevice(): Promise<Device | null> {
    const found = await shelf.device();
    if (found?.stopped) stoppedHere = true;
    return found && stoppedHere ? { ...found, stopped: true } : found;
  }
  const revokedBy = (error: unknown): boolean =>
    (error as { detail?: { code?: unknown } } | null)?.detail?.code === REVOKED;
  const dropList = (): Promise<void> =>
    copyTurn(async () => {
      if (!copies || !device) return options.dropCopy?.();
      copyDue = 0;
      // The names go first, whatever else can be written. A list that is on its way to
      // any window does not count any more, and to say so takes no storage.
      await copies.forget();
      await loadCopy();
      const turn = nextTurn();
      hold({ ...bare(), kept_at: turn, turn });
      await keep();
    });
  /**
   * How much this window knows. Each change of the copy gets a higher number, in all
   * windows, so whatever was asked for before a change can be told from what came after.
   */
  const mark = (): number => kept?.turn ?? 0;
  // As a rule it is the time. But the clock of a tablet can be set back.
  const nextTurn = (): number => Math.max(now(), mark() + 1);

  function correct(found: KeptCopy, changes: Correction[]): KeptCopy {
    if (!changes.length) return found;
    const others = <T extends { serial: string }>(some: T[]): T[] =>
      some.filter(
        (one) => !changes.some(({ serial }) => same(serial, one.serial)),
      );
    return {
      ...found,
      serials: [
        ...others(found.serials),
        ...changes.flatMap(({ view }) => view ?? []),
      ],
      corrected: [...others(found.corrected ?? []), ...changes],
    };
  }
  /** The last change of a dialyzer, and how it is since. */
  function lastOf(serial: string) {
    const its = (one: { serial: string }) => same(one.serial, serial);
    const news = kept?.corrected?.filter(its).at(-1);
    return {
      at: news?.at ?? kept?.kept_at ?? 0,
      view: (news ? news.view : copy?.serials.find(its)) ?? null,
    };
  }
  /** Changes the copy, or what there is until the first one. */
  const amend = (change: Change): Promise<void> =>
    copyTurn(() => amendHere(change));
  /** The same, for work that has its turn already. */
  async function amendHere(change: Change): Promise<void> {
    if (!copies || !device) return;
    try {
      // Another page of this browser can have changed it.
      await loadCopy();
      const turn = nextTurn();
      const found = change(kept ?? bare(), turn);
      if (!found && !missed.length) return;
      hold({ ...(found ?? bare()), turn });
      return await keep();
    } catch {
      // No list is better than one that calls a used dialyzer available. It can also be
      // deleted while the storage is full.
      await copies.keepCopy(null).catch(() => {});
    }
    const turn = nextTurn();
    missed.push({ change, turn });
    const from = bare();
    hold({ ...(change(from, turn) ?? from), kept_at: turn, turn });
    try {
      // Another window can have saved something meanwhile, and that stays.
      await loadCopy();
      await keep();
    } catch {
      // It is repeated with the next change.
    }
  }
  /**
   * The server said how a dialyzer is, or that it is no longer as in the copy.
   * `asked` is the mark from when somebody asked.
   */
  const learn = (
    serial: string,
    view: Correction["view"],
    asked = mark(),
  ): Promise<void> =>
    amend((from, turn) => {
      const last = lastOf(serial);
      // Which of the two the server said later is not known.
      const late = view !== null && last.at > asked;
      if (late && alike(last.view, view)) return null;
      return correct(from, [{ serial, view: late ? null : view, at: turn }]);
    });
  /**
   * The server has a dialyzer on record for this treatment, or several. A list that
   * counts this use of it knows better whether it is free again.
   */
  async function recorded(
    session_id: string,
    uses: { serial: string; use_no: number }[] = [],
  ): Promise<void> {
    const older = () =>
      uses.filter(({ serial, use_no }) => {
        const { view } = lastOf(serial);
        return view === null || !(view.uses >= use_no);
      });
    if (hasUse(session_id) && !older().length) return;
    await amend((from, turn) => {
      const gone = older().map(({ serial }) => ({
        serial,
        view: null,
        at: turn,
      }));
      const used = [...(from.used ?? []), { session_id, at: turn }];
      return {
        ...correct(from, gone),
        ...(!hasUse(session_id) && { used }),
      };
    });
  }
  /** The server said when they began or ended. */
  async function told(sessions: Told[]): Promise<void> {
    if (!copies || !device) return;
    const news = () => sessions.flatMap((one) => newer(one) ?? []);
    if (!news().length) return;
    await amend((from, turn) => note(from, news(), turn));
    if (!closed) changed();
  }
  /**
   * What this answer adds to what is known, or null. Nothing opens a treatment again,
   * so a slow answer from before only lacks something.
   */
  function newer({ session_id, ...one }: Told): Told | null {
    const known = toldOf(session_id);
    const started_at = known?.started_at ?? one.started_at ?? null;
    const ended_at = known?.ended_at ?? one.ended_at ?? null;
    if (
      started_at === (known?.started_at ?? null) &&
      ended_at === (known?.ended_at ?? null)
    )
      return null;
    // An end that was sent can still arrive, until the server gave one.
    const sent = ended_at ? [] : (known?.sent ?? []);
    return { session_id, started_at, ended_at, sent };
  }
  const note = (from: KeptCopy, some: Told[], turn: number): KeptCopy => ({
    ...from,
    told: [
      ...(from.told ?? []).filter(({ session_id }) =>
        some.every((one) => one.session_id !== session_id),
      ),
      ...some.map((one) => ({ ...one, at: turn })),
    ],
  });
  /**
   * Before an end goes to the server. From then on no window saves a later use, and it
   * is refused if one waits here, because the server cannot know of it.
   */
  const reserveEnd = (
    session_id: string,
    at: string,
    key: string,
  ): Promise<void> =>
    copyTurn(async () => {
      await load(true);
      // One of these can be such a use.
      if (unreadable.length) throw refusal("store_unread");
      if (usedAfter(session_id, at))
        throw refusal("use_after_end", "occurred_at");
      if (!copies || !device || toldOf(session_id)?.ended_at) return;
      const reserve: Change = (from, turn) => {
        const known = toldOf(session_id);
        const others = (known?.sent ?? []).filter((one) => one.key !== key);
        const sent = [...others, { key, at }];
        return note(from, [{ ...known, session_id, sent }], turn);
      };
      await amendHere(reserve);
      if (!missed.length) return;
      // The other windows would not know, so it does not go out.
      missed = missed.filter(({ change }) => change !== reserve);
      await loadCopy().catch(() => {});
      throw refusal("store_unread");
    });
  /** The server refused that end, so it never comes. */
  async function endRefused(session_id: string, key: string): Promise<void> {
    await amend((from, turn) => {
      const known = toldOf(session_id);
      if (!known?.sent?.some((one) => one.key === key)) return null;
      const sent = known.sent.filter((one) => one.key !== key);
      return note(from, [{ ...known, sent }], turn);
    });
  }
  const toldOf = (session_id: string) =>
    kept?.told?.find((one) => one.session_id === session_id);
  /** As this tablet knows them. Of two ends, nobody knows which one counts. */
  function timesOf(session_id: string): {
    start: string | null;
    end: string | null;
  } {
    const known = toldOf(session_id);
    const listed = [...(copy?.sessions ?? []), ...(copy?.scanned ?? [])].find(
      (one) => one.session_id === session_id,
    );
    const sent = (known?.sent ?? []).map(({ at }) => at);
    const end = [ends.get(session_id), known?.ended_at, ...sent]
      .flatMap((one) => one ?? [])
      .sort((one, other) => Date.parse(one) - Date.parse(other))[0];
    const start =
      known?.started_at ?? listed?.started_at ?? starts.get(session_id);
    return { start: start ?? null, end: end ?? null };
  }
  const isOver = (session_id: string): boolean =>
    over.has(session_id) || !!toldOf(session_id)?.ended_at;
  const hasUse = (session_id: string): boolean =>
    [...(kept?.used ?? []), ...(copy?.scanned ?? [])].some(
      (one) => one.session_id === session_id,
    );

  /** `reason` says since when the server has it. No copy from before lives longer. */
  function forgotten({ body, reason }: Seen): boolean {
    // Whoever does not scan cannot see what the copy lists.
    if (!copies || now() - Date.parse(reason ?? "") < COPY_LIVES) return false;
    // The copy has the time of the server, and the clock of a tablet can be corrected.
    const lists = [copy?.sessions, copy?.scanned, copy?.booked];
    return !lists.some((list) =>
      list?.some((one) => one.session_id === (body as OwnBody).session_id),
    );
  }
  /** The server has it. */
  const taken = (entry: Seen, how = TAKEN): Promise<void> =>
    synced(entry)
      ? shelf.remove(entry.event_id)
      : shelf.settle(entry.event_id, how, new Date(now()).toISOString());

  /** `turned`: this has its turn for the copy already. */
  async function load(turned = false): Promise<void> {
    const look = ++looks;
    device = await thisDevice();
    await (turned ? tidy() : copyTurn(tidy));
    free = (await options.free?.().catch(() => null)) ?? null;
    const read: Seen[] = [];
    const lost: typeof unreadable = factsLost ? ["facts"] : [];
    const ended = new Set<string>();
    const refusedEnds = new Set<string>();
    const times = new Map<string, string>();
    // Of two ends, nobody knows yet which one the server takes.
    const began = new Map<string, string>();
    const endOf = (body: OwnBody): void => {
      if (body.kind === "paper")
        began.set(body.session_id, body.request.started_at);
      const at =
        body.kind === "paper"
          ? body.request.ended_at
          : body.request.occurred_at;
      const other = times.get(body.session_id);
      if (!other || Date.parse(at) < Date.parse(other))
        times.set(body.session_id, at);
    };
    // Without its key, what is still here cannot be read, but it is here.
    for (const row of await shelf.rows()) {
      try {
        if (!device) throw new Error("The key of this tablet is gone");
        const plain = await subtle.decrypt(
          {
            name: "AES-GCM",
            iv: row.iv,
            additionalData: label(row.event_id),
          },
          device!.key,
          row.data,
        );
        const entry = JSON.parse(new TextDecoder().decode(plain)) as Entry;
        // Nobody could tell the server which tablet sends it, so it never goes out. Its
        // author has to look whether it arrived. The others go out, to be judged.
        const never =
          device.stopped &&
          row.status === null &&
          !synced({ ...entry, ...row });
        if (never) read.push({ ...entry, ...row, status: "stopped" });
        else if (row.status !== TAKEN && row.status !== SEEN)
          read.push({ ...entry, ...row });
        else if (forgotten({ ...entry, ...row }))
          await shelf.remove(row.event_id);
        else {
          const body = entry.body as OwnBody;
          (row.status === TAKEN ? ended : refusedEnds).add(body.session_id);
          if (row.status === TAKEN) endOf(body);
        }
      } catch {
        lost.push(row.event_id);
      }
    }
    // A slower look from before knows less than what is shown.
    if (look < shown) return;
    shown = look;
    entries = read;
    over = ended;
    for (const { body, status: settled } of read)
      if (!(body.kind === "use" || body.kind === "reading")) {
        (settled === null ? ended : refusedEnds).add(body.session_id);
        if (settled === null) endOf(body);
      }
    ends = times;
    starts = began;
    perhapsOver = new Set([...ended, ...refusedEnds]);
    unreadable = lost;
    if (!closed) changed();
  }

  /** False means that nothing was saved, because this tablet is not set up. */
  async function save(
    event_id: string,
    body: EntryBody,
    seen?: Looked,
    until?: string | null,
  ): Promise<boolean> {
    if (!device?.enrolled || device.stopped) return false;
    // Another window that asks what waits, before a start or a release, waits for this.
    if (body.kind === "reading") {
      const { device_id } = device;
      const keep = () => copyTurn(() => add(event_id, body, true));
      const stored = await keep().catch((error: unknown) => {
        unsaved.set(event_id, { me, device_id, body });
        if (!closed) changed();
        throw error;
      });
      // Also if it was entered once more, for the same moment.
      if (stored)
        for (const [id, { body: other }] of unsaved)
          if (id === event_id || sameReading(other, body)) unsaved.delete(id);
      if (!closed) changed();
      return stored;
    }
    // An end waits too, so that a use never misses one.
    if (body.kind !== "use")
      return copyTurn(async () => {
        await load(true);
        // One of these can be a use after this end.
        if (unreadable.length) throw refusal("store_unread");
        const end =
          body.kind === "paper"
            ? body.request.ended_at
            : body.request.occurred_at;
        if (usedAfter(body.session_id, end, event_id))
          throw refusal("use_after_end", "occurred_at");
        return add(event_id, body, true);
      });
    return copyTurn(async () => {
      // Another page can have used or changed the dialyzer since this one looked.
      await load(true);
      if (entries.every((entry) => entry.event_id !== event_id)) {
        // One of these can be the end of this treatment, or this dialyzer.
        if (unreadable.length) throw refusal("store_unread");
        if (waitsFor(body.session_id) || hasUse(body.session_id))
          throw refusal("use_already_recorded");
        const { start, end } = timesOf(body.session_id);
        if (start && Date.parse(body.request.occurred_at) < Date.parse(start))
          throw refusal("reversed_times");
        if (end && Date.parse(body.request.occurred_at) > Date.parse(end))
          throw refusal("after_session_end");
        // Without the zone of the centre, it can be the next day there already.
        const { occurred_at } = body.request;
        const day = () =>
          dayOf(occurred_at) ?? dayIn("Etc/GMT-14", occurred_at);
        if (until && until < day()) throw refusal("lot_expired");
        if (takenHere(body.request.serial, body.session_id))
          throw refusal("serial_in_use");
        if (seen && changedHere(seen)) throw refusal("serial_changed");
      }
      return add(event_id, body, true);
    });
  }
  async function add(
    event_id: string,
    body: EntryBody,
    turned = false,
  ): Promise<boolean> {
    if (entries.some((entry) => entry.event_id === event_id)) return true;
    // Another window can have heard that the tablet was stopped.
    device = await thisDevice();
    if (!device?.enrolled || device.stopped) return false;
    const entry: Entry = {
      recorded_by: me,
      saved_at: new Date(now()).toISOString(),
      body,
      counted: true,
    };
    const sealed = await seal(event_id, entry);
    await shelf.add({ event_id, ...sealed });
    reached = false;
    failures = Math.max(failures, 1);
    next = Math.max(next, now() + FIRST_WAIT);
    // It is stored, so nobody may hear that it was not.
    await load(turned).catch(() => {
      entries = [
        ...entries,
        { ...entry, event_id, status: null, reason: null },
      ];
      if (!closed) changed();
    });
    return true;
  }

  const mine = () => entries.filter((entry) => entry.recorded_by === me);
  const due = () => mine().filter((entry) => entry.status === null);
  // The server refuses a use for good if its treatment did not arrive yet, and only
  // whoever entered that can send it.
  const ready = () =>
    due().filter(
      ({ body }) =>
        body.kind !== "use" ||
        !entries.some(
          (other) =>
            other.recorded_by !== me &&
            other.status === null &&
            other.body.kind === "paper" &&
            other.body.session_id === body.session_id,
        ),
    );

  // A first request may have arrived although no answer did.
  async function arrived(entry: Seen): Promise<boolean> {
    return (
      entry.body.kind !== "reading" && (await server.known(entry.event_id))
    );
  }
  async function settle(
    entry: Seen,
    result: string,
    reason: string | null,
  ): Promise<void> {
    // Whatever was decided, the copy does not know it.
    if (entry.body.kind === "use") await learn(entry.body.request.serial, null);
    // It can have arrived before it was saved here, as another command. The receipt of a
    // reading says all: it was recorded, and stopped the loop if it had to.
    const has =
      result === "accepted" ||
      (entry.body.kind === "reading"
        ? await server.known(entry.event_id)
        : reason === "command_conflict" && (await arrived(entry)));
    if (entry.body.kind === "use" && (has || reason === "use_already_recorded"))
      await recorded(entry.body.session_id);
    if (has) await taken(entry);
    else await shelf.settle(entry.event_id, result, reason ?? "");
  }
  // A refusal is final here. Its author has to look at it.
  async function deliverOwn(entry: Seen, body: OwnBody): Promise<void> {
    if (!server.own) throw new Error("This entry has no way to the server");
    try {
      await server.own(entry.event_id, body);
    } catch (error) {
      if (![404, 409, 422].includes(status(error))) throw error;
      const { code } = ((error as { detail?: unknown }).detail ?? {}) as {
        code?: unknown;
      };
      await settle(
        entry,
        "refused",
        typeof code === "string" ? code : "unknown",
      );
      return;
    }
    await taken(entry);
  }
  async function deliver(batch: (Seen & { body: SyncBody })[]): Promise<void> {
    const sequences = new Map(
      (await shelf.rows()).map((row) => [row.event_id, row.sequence]),
    );
    for (const { event_id, body, reason } of batch)
      if (body.kind === "use" && reason !== SENT)
        await shelf.settle(event_id, null, SENT);
    const { results } = await server
      .sync(
        device!.device_id,
        batch.map((entry) => ({
          sequence: sequences.get(entry.event_id)!,
          event_id: entry.event_id,
          recorded_by: entry.recorded_by,
          body: entry.body,
        })),
      )
      .catch(async (error: unknown) => {
        if (STOPPED.includes(status(error)))
          await stop(revokedBy(error)).catch(() => {});
        throw error;
      });
    // Before anything else, because the next answer can be a long time away.
    if (results.some(({ reason }) => reason === REVOKED))
      await stop(true).catch(() => {});
    for (const entry of batch) {
      const found = results.find((one) => one.event_id === entry.event_id);
      if (found && found.status !== "retry")
        await settle(entry, found.status, found.reason);
    }
  }
  /**
   * The end of a treatment does not say which tablet sends it. So ask first whether
   * this one still counts. Only for people who scan does the server tell.
   */
  async function stillCounts(): Promise<void> {
    if (!copies) return;
    try {
      await copies.fetch(device!.device_id);
    } catch (error) {
      if (STOPPED.includes(status(error))) await stop(revokedBy(error));
      if (!revokedBy(error)) throw error;
    }
  }
  async function deliverSynced(
    some: (Seen & { body: SyncBody })[],
  ): Promise<void> {
    try {
      await deliver(some);
    } catch (error) {
      if (status(error) !== 422) throw error;
      // The server cannot read one of them. Find it, and send the others.
      for (const entry of some)
        try {
          await deliver([entry]);
        } catch (single) {
          if (status(single) !== 422) throw single;
          await shelf.settle(entry.event_id, "rejected", "");
        }
    }
  }
  async function sendAll(): Promise<void> {
    await load();
    const tried = new Set<string>();
    for (;;) {
      const batch = ready()
        .filter((entry) => !tried.has(entry.event_id))
        .slice(0, MOST);
      if (!batch.length || closed) return;
      const left: Seen[] = [];
      for (const entry of batch) {
        tried.add(entry.event_id);
        // A receipt does not say whether the use counted. Only a repeat does.
        const repeat =
          entry.body.kind === "use" &&
          (entry.reason === SENT || !entry.counted);
        if (!repeat && (await arrived(entry)))
          await settle(entry, "accepted", null);
        else left.push(entry);
      }
      // In the order in which they were saved: a use may need the treatment before it.
      while (left.length) {
        const [first] = left;
        if (!synced(first!)) {
          // Each time, because it can have been stopped since the last answer.
          if (!device?.stopped) await stillCounts();
          if (!device?.stopped)
            await deliverOwn(first!, first!.body as OwnBody);
          left.shift();
          continue;
        }
        const end = left.findIndex((entry) => !synced(entry));
        await deliverSynced(
          left.splice(0, end < 0 ? left.length : end).filter(synced),
        );
      }
      await load();
    }
  }

  /** What did not fit before can fit now. */
  async function storeUnsaved(): Promise<void> {
    for (const [event_id, { me: author, body }] of unsavedHere())
      if (author === me) await save(event_id, body).catch(() => {});
  }
  /** Sends what is due. `hurry` does not wait for the next attempt. */
  function send(hurry = false): Promise<void> {
    if (sending) return sending;
    const some = due().length || unsavedHere().length;
    if (!device?.enrolled || !some || (!hurry && now() < next))
      return Promise.resolve();
    sending = alone(`di-care-send-${device.device_id}`, async () => {
      await storeUnsaved();
      if (!due().length) {
        next = now() + FIRST_WAIT;
        return;
      }
      try {
        await sendAll();
        reached = true;
        refused = null;
        failures = 0;
        next = due().length ? now() + FIRST_WAIT : 0;
      } catch (error) {
        const code = status(error);
        reached = code !== 0 && code < 500;
        refused = reached ? String(code) : null;
        next = now() + Math.min(FIRST_WAIT * 2 ** failures++, LONGEST_WAIT);
      }
    }).finally(async () => {
      sending = null;
      await load();
    });
    return sending;
  }

  /** Gets the copy for a scan. A stopped tablet has to forget the one it has. */
  function refresh(hurry = false): Promise<void> {
    if (copying) return copying;
    if (!copies || !device?.enrolled || device.stopped)
      return Promise.resolve();
    if (!hurry && now() < copyDue) return Promise.resolve();
    copying = (async () => {
      copyDue = now() + COPY_AGAIN;
      try {
        const { ask, since } = await copyTurn(async () => {
          await loadCopy();
          // Not on top of what nobody can read.
          return { ask: factsLost ? null : await copies.ask(), since: mark() };
        });
        if (ask === null) return;
        const found = await copies.fetch(device.device_id);
        await copyTurn(async () => {
          await loadCopy();
          // The server refused another window since. It can have stopped the tablet.
          if (factsLost || (await copies.asked()) !== ask) return;
          // Another window asked at the same time, and got a newer one.
          if (
            copy &&
            (copy.kept_at ?? 0) > since &&
            Date.parse(copy.taken_at) > Date.parse(found.taken_at)
          )
            return;
          // What was learned meanwhile can be newer than this answer, or older. So a
          // stop stays, and a dialyzer is free only if both say so.
          const late = ({ at }: { at: number }) => at > since;
          const stops = (kept?.corrected ?? []).filter(late).map((one) => {
            const { serial, view } = one;
            if (!view || !usable(view)) return one;
            const there = found.serials.find((s) => same(s.serial, serial));
            return alike(there ?? null, view) ? one : { ...one, view: null };
          });
          const lists = (id: string) =>
            [found.sessions, found.scanned, found.booked].some((list) =>
              list?.some((one) => one.session_id === id),
            );
          // The last ones, and not those of the last days, because a clock can jump.
          const counts = (
            one: { session_id: string } & Partial<Told>,
            place: number,
            all: unknown[],
          ) =>
            place >= all.length - MOST_KEPT ||
            lists(one.session_id) ||
            !!one.sent?.length;
          const scanned = (found.scanned ?? []).map((one) => one.session_id);
          const turn = nextTurn();
          const next = {
            ...correct(found, stops),
            // A list of what runs now says nothing about what is over.
            used: [
              ...(kept?.used ?? []).filter(
                (one) => !scanned.includes(one.session_id),
              ),
              ...scanned.map((session_id) => ({ session_id, at: turn })),
            ].filter(counts),
            told: (kept?.told ?? []).filter(counts),
            kept_at: turn,
            turn,
          };
          hold(next);
          await keep();
          await copies.keepCopy(
            await seal("copy", { ...found, kept_at: turn }),
          );
        });
        reached = true;
        copyDue = now() + COPY_EVERY;
      } catch (error) {
        const code = status(error);
        reached = code !== 0 && code < 500;
        if (STOPPED.includes(code)) {
          await stop(revokedBy(error));
          copyDue = now() + COPY_AGAIN;
        }
      }
    })().finally(async () => {
      copying = null;
      await load();
    });
    return copying;
  }
  // A dialyzer that waits here is taken, whatever the copy says.
  const inUse = (serial: string): boolean =>
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        same(body.request.serial, serial),
    );
  /** Another session has it, in an entry that still waits here. */
  const takenHere = (serial: string, session_id: string): boolean =>
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        body.session_id !== session_id &&
        same(body.request.serial, serial),
    );
  /** Since somebody looked at it, the server said something else, to any page. */
  function changedHere({ view, at }: Looked): boolean {
    // What was known then is gone, and with it what was learned since.
    if (mark() < at) return true;
    const last = lastOf(view.serial);
    // A newer list that does not have it can be one that leaves something out. Then
    // somebody has to look again, too.
    return last.at > at && !alike(last.view, view);
  }
  /** The day at the centre, or null if this tablet does not know its zone. */
  const dayOf = (moment: string): string | null =>
    copy?.timezone ? dayIn(copy.timezone, moment) : null;
  /** A use waits here that this end would leave out. A saved end is only repeated. */
  const usedAfter = (
    session_id: string,
    end: string,
    event_id?: string,
  ): boolean =>
    entries.every((entry) => entry.event_id !== event_id) &&
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        body.session_id === session_id &&
        Date.parse(body.request.occurred_at) > Date.parse(end),
    );
  const waitsFor = (session_id: string): boolean =>
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        body.session_id === session_id,
    );

  const unsent = (kind: OwnBody["kind"]) =>
    entries.filter(
      ({ body, status: settled }) => settled === null && body.kind === kind,
    ) as (Seen & { body: OwnBody })[];
  // Treatments from paper that still wait here can be scanned for as well.
  function running(): WorkingCopy["sessions"] {
    const booked = copy?.booked ?? [];
    const entered = unsent("paper").flatMap(({ body }) => {
      const found = booked.find((one) => one.session_id === body.session_id);
      if (!found || body.kind !== "paper") return [];
      const { shift_code: _, ...session } = found;
      return [{ ...session, version: 1, station_id: body.request.station_id }];
    });
    return [...(copy?.sessions ?? []), ...entered];
  }

  /** Makes the key and registers this tablet. A repeat sends the same request. */
  async function setUp(): Promise<void> {
    device = await shelf.begin(
      (await shelf.device()) ?? {
        device_id: createId(),
        key: await subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
          "encrypt",
          "decrypt",
        ]),
        enrol_key: createId(),
        enrol_at: new Date(now()).toISOString(),
        enrolled: false,
      },
    );
    if (!device.enrolled) {
      await server.enrol(device);
      await shelf.enrolled();
    }
    await load();
  }

  return {
    load,
    save,
    send,
    setUp,
    /** After its author has dealt with it. Unsent entries cannot be removed. */
    dismiss: async (event_id: string): Promise<void> => {
      const found = mine().find((e) => e.event_id === event_id);
      if (!found || found.status === null) return;
      await taken(found, SEEN);
      await load();
    },
    /** After the meters were read again. Nobody can ever send these. */
    forgetUnreadable: async (): Promise<void> => {
      // One of them can be the end of a treatment that the copy still calls running.
      await copyTurn(async () => {
        await options.dropCopy?.();
        // Another window can have done this already, and learned something since.
        await loadCopy();
        if (factsLost) await (copies ?? options.facts)?.keepFacts(null);
      });
      for (const event_id of unreadable) await shelf.remove(event_id);
      await load();
    },
    /** All of them, or the one that arrived after all. */
    forgetUnsaved: (event_id?: string): void => {
      if (event_id === undefined)
        unsavedHere().forEach(([id]) => unsaved.delete(id));
      else if (!unsaved.delete(event_id)) return;
      if (!closed) changed();
    },
    refresh,
    mark,
    learn,
    recorded,
    dayOf,
    patientOf: (session_id: string): string | null =>
      [
        ...(copy?.sessions ?? []),
        ...(copy?.scanned ?? []),
        ...(copy?.booked ?? []),
      ].find((one) => one.session_id === session_id)?.patient_id ?? null,
    waitsFor,
    takenHere,
    changedHere,
    endedHere: (session_id: string): boolean =>
      // What cannot be read can be the end of any treatment.
      unreadable.length > 0 ||
      perhapsOver.has(session_id) ||
      timesOf(session_id).end !== null,
    timesOf,
    told,
    reserveEnd,
    endRefused,
    /** Null means that this tablet knows nothing at all. */
    copy: (): WorkingCopy | null =>
      copy && {
        ...copy,
        serials: copy.serials.map((serial) =>
          inUse(serial.serial) ? { ...serial, in_use: true } : serial,
        ),
      },
    view: (): TabletView => {
      const others = entries.filter(
        (entry) => entry.recorded_by !== me && entry.status === null,
      );
      return {
        enrolled: device ? device.enrolled : null,
        ...(device?.stopped && { stopped: true }),
        reached,
        waiting: due(),
        attention: mine().filter((entry) => entry.status !== null),
        others: others.length,
        otherReadings: others.filter((e) => e.body.kind === "reading").length,
        unreadable: unreadable.length,
        unsaved: unsavedHere().length,
        uncounted: entries.filter(
          ({ body, status: settled }) =>
            body.kind === "reading" &&
            settled !== null &&
            settled !== "contested",
        ).length,
        refused,
        device_id: device?.device_id ?? null,
        copied: copy?.taken_at ?? null,
        complete: copy?.complete ?? true,
        running: running().filter(
          ({ session_id }) => !waitsFor(session_id) && !hasUse(session_id),
        ),
        booked: (copy?.booked ?? []).filter(
          ({ session_id }) => !isOver(session_id),
        ),
        open: [...(copy?.sessions ?? []), ...(copy?.scanned ?? [])].filter(
          ({ session_id }) => !isOver(session_id),
        ),
        stations: copy?.stations ?? [],
        meters: copy?.meters ?? [],
        since:
          entries
            .filter((entry) => entry.status === null)
            .map((entry) => entry.saved_at)
            .sort()[0] ?? null,
        free,
      };
    },
    close: (): void => {
      closed = true;
      void (sending ?? Promise.resolve()).finally(() => shelf.close());
    },
  };
}
