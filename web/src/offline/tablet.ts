import type { WorkingCopy } from "../generated/client.ts";
import type {
  Copies,
  Device,
  Entry,
  EntryBody,
  Seen,
  Server,
  Shelf,
  TabletView,
} from "./types.ts";

const MOST = 50; // As the server allows in one request.
const FIRST_WAIT = 10_000;
const LONGEST_WAIT = 300_000;
const COPY_EVERY = 300_000;
const COPY_AGAIN = 15_000;
// An older copy knows too little about what others have used.
const COPY_LIVES = 12 * 3_600_000;

export type TabletOptions = {
  shelf: Shelf;
  server: Server;
  copies?: Copies;
  // The person who is signed in. Only this person's entries are shown and sent.
  me: string;
  changed: () => void;
  now?: () => number;
  createId?: () => string;
  // Runs the work unless another tab of this tablet is sending.
  alone?: (name: string, work: () => Promise<void>) => Promise<void>;
};
export type Tablet = ReturnType<typeof createTablet>;

const status = (error: unknown): number => {
  const found = (error as { status?: unknown } | null)?.status;
  return typeof found === "number" ? found : 0;
};

export const same = (one: string, other: string): boolean =>
  one.trim().toUpperCase() === other.trim().toUpperCase();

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
  let unreadable = 0;
  let reached = true;
  let refused: string | null = null;
  let failures = 0;
  let next = 0;
  let sending: Promise<void> | null = null;
  let closed = false;
  let copy: WorkingCopy | null = null;
  let copyDue = 0;
  let copying: Promise<void> | null = null;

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
  async function loadCopy(): Promise<void> {
    const sealed = device && copies ? await copies.copy() : null;
    copy = null;
    if (!sealed) return;
    try {
      const plain = await subtle.decrypt(
        { name: "AES-GCM", iv: sealed.iv, additionalData: label("copy") },
        device!.key,
        sealed.data,
      );
      const found = JSON.parse(new TextDecoder().decode(plain)) as WorkingCopy;
      if (now() - Date.parse(found.taken_at) < COPY_LIVES) copy = found;
    } catch {
      // Unreadable is as good as none.
    }
    if (!copy) await copies!.keepCopy(null);
  }

  async function load(): Promise<void> {
    device = await shelf.device();
    await loadCopy();
    const read: Seen[] = [];
    let lost = 0;
    for (const row of device ? await shelf.rows() : []) {
      try {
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
        read.push({ ...entry, ...row });
      } catch {
        lost++;
      }
    }
    entries = read;
    unreadable = lost;
    if (!closed) changed();
  }

  /** False means that nothing was saved, because this tablet is not set up. */
  async function save(event_id: string, body: EntryBody): Promise<boolean> {
    if (!device?.enrolled) return false;
    if (entries.some((entry) => entry.event_id === event_id)) return true;
    const entry: Entry = {
      recorded_by: me,
      saved_at: new Date(now()).toISOString(),
      body,
    };
    await shelf.add({ event_id, ...(await seal(event_id, entry)) });
    reached = false;
    failures = Math.max(failures, 1);
    next = Math.max(next, now() + FIRST_WAIT);
    await load();
    return true;
  }

  const mine = () => entries.filter((entry) => entry.recorded_by === me);
  const due = () => mine().filter((entry) => entry.status === null);

  // A first request may have arrived although no answer did.
  async function arrived(entry: Seen): Promise<boolean> {
    return entry.body.kind === "use" && (await server.known(entry.event_id));
  }
  async function settle(
    entry: Seen,
    result: string,
    reason: string | null,
  ): Promise<void> {
    if (
      result === "accepted" ||
      (reason === "command_conflict" && (await arrived(entry)))
    )
      await shelf.remove(entry.event_id);
    else await shelf.settle(entry.event_id, result, reason ?? "");
  }
  async function deliver(batch: Seen[]): Promise<void> {
    const sequences = new Map(
      (await shelf.rows()).map((row) => [row.event_id, row.sequence]),
    );
    const { results } = await server.sync(
      device!.device_id,
      batch.map((entry) => ({
        sequence: sequences.get(entry.event_id)!,
        event_id: entry.event_id,
        recorded_by: entry.recorded_by,
        body: entry.body,
      })),
    );
    for (const entry of batch) {
      const found = results.find((one) => one.event_id === entry.event_id);
      if (found && found.status !== "retry")
        await settle(entry, found.status, found.reason);
    }
  }
  async function sendAll(): Promise<void> {
    await load();
    const tried = new Set<string>();
    for (;;) {
      const batch = due()
        .filter((entry) => !tried.has(entry.event_id))
        .slice(0, MOST);
      if (!batch.length || closed) return;
      const left: Seen[] = [];
      for (const entry of batch) {
        tried.add(entry.event_id);
        if (await arrived(entry)) await shelf.remove(entry.event_id);
        else left.push(entry);
      }
      try {
        if (left.length) await deliver(left);
      } catch (error) {
        if (status(error) !== 422) throw error;
        // The server cannot read one of them. Find it, and send the others.
        for (const entry of left)
          try {
            await deliver([entry]);
          } catch (single) {
            if (status(single) !== 422) throw single;
            await shelf.settle(entry.event_id, "rejected", "");
          }
      }
      await load();
    }
  }

  /** Sends what is due. `hurry` does not wait for the next attempt. */
  function send(hurry = false): Promise<void> {
    if (sending) return sending;
    if (!device?.enrolled || !due().length || (!hurry && now() < next))
      return Promise.resolve();
    sending = alone(`di-care-send-${device.device_id}`, async () => {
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
    if (!copies || !device?.enrolled || (!hurry && now() < copyDue))
      return Promise.resolve();
    copying = (async () => {
      copyDue = now() + COPY_AGAIN;
      try {
        const found = await copies.fetch(device.device_id);
        await copies.keepCopy(await seal("copy", found));
        reached = true;
        copyDue = now() + COPY_EVERY;
      } catch (error) {
        const code = status(error);
        reached = code !== 0 && code < 500;
        if ([403, 404, 409].includes(code)) await copies.keepCopy(null);
      }
    })().finally(async () => {
      copying = null;
      await load();
    });
    return copying;
  }
  // A dialyzer that waits here is taken, whatever the copy says.
  const taken = (serial: string): boolean =>
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        same(body.request.serial, serial),
    );
  const waitsFor = (session_id: string): boolean =>
    entries.some(
      ({ body, status: settled }) =>
        settled === null &&
        body.kind === "use" &&
        body.session_id === session_id,
    );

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
      if (!mine().some((e) => e.event_id === event_id && e.status !== null))
        return;
      await shelf.remove(event_id);
      await load();
    },
    refresh,
    waitsFor,
    /** Null means that this tablet knows nothing at all. */
    copy: (): WorkingCopy | null =>
      copy && {
        ...copy,
        serials: copy.serials.map((serial) =>
          taken(serial.serial) ? { ...serial, in_use: true } : serial,
        ),
      },
    view: (): TabletView => {
      const others = entries.filter(
        (entry) => entry.recorded_by !== me && entry.status === null,
      );
      return {
        enrolled: device ? device.enrolled : null,
        reached,
        waiting: due(),
        attention: mine().filter((entry) => entry.status !== null),
        others: others.length,
        otherReadings: others.filter((e) => e.body.kind === "reading").length,
        unreadable,
        refused,
        device_id: device?.device_id ?? null,
        copied: copy?.taken_at ?? null,
        complete: copy?.complete ?? true,
        running:
          copy?.sessions.filter(({ session_id }) => !waitsFor(session_id)) ??
          [],
      };
    },
    close: (): void => {
      closed = true;
      void (sending ?? Promise.resolve()).finally(() => shelf.close());
    },
  };
}
