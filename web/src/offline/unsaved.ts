import type { ReadingRequest } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { fromCode } from "../shell/words.js";

/**
 * A reading that is neither on the server nor in the store of this tablet, as far as
 * anybody knows. It names a meter and a person, and no patient.
 */
export type Unsaved = {
  // The key of its first request, so that a repeat has no second effect.
  id: string;
  me: string;
  // Null if this browser cannot read what it kept.
  request: ReadingRequest | null;
  // Why the server did not take it. Then only a person can settle it.
  refused?: string;
};
type Place = Pick<
  Storage,
  "length" | "key" | "getItem" | "setItem" | "removeItem"
>;
export type UnsavedOptions = {
  // One centre of one operator.
  name: string;
  me: string;
  // Every page of this browser sees it, and it is not the store that was full.
  storage: () => Place;
  send: (id: string, request: ReadingRequest) => Promise<unknown>;
  changed: () => void;
  now?: () => number;
};
export type UnsavedList = ReturnType<typeof createUnsaved>;

const AGAIN = 15_000;
const same = (one: ReadingRequest | null, other: ReadingRequest): boolean =>
  one !== null &&
  one.meter_id === other.meter_id &&
  one.value === other.value &&
  one.captured_at === other.captured_at;

/** While one of these is open, no session starts and no loop is released here. */
export function createUnsaved(options: UnsavedOptions) {
  const { me, changed } = options;
  const now = options.now ?? Date.now;
  const start = `di-care-unsaved/${options.name}/`;
  // What the storage refused as well. Only this page knows of it.
  const memory = new Map<string, Unsaved>();
  let next = 0;
  let sending: Promise<void> | null = null;

  function read(id: string, text: string | null): Unsaved {
    try {
      const { me: author, request, refused } = JSON.parse(text ?? "");
      if (typeof author === "string" && request?.meter_id)
        return { id, me: author, request, ...(refused && { refused }) };
    } catch {
      // It still stands for a reading.
    }
    return { id, me: "", request: null };
  }
  function list(): Unsaved[] {
    const found = new Map(memory);
    try {
      const place = options.storage();
      for (let n = 0; n < place.length; n++) {
        const key = place.key(n);
        if (!key?.startsWith(start)) continue;
        const id = key.slice(start.length);
        found.set(id, read(id, place.getItem(key)));
      }
    } catch {
      // This browser keeps nothing, so only this page knows.
    }
    return [...found.values()];
  }
  function write(one: Unsaved): void {
    const { id, ...rest } = one;
    try {
      options.storage().setItem(start + id, JSON.stringify(rest));
      memory.delete(id);
    } catch {
      memory.set(id, one);
    }
  }
  function drop(ids: string[]): void {
    if (!ids.length) return;
    for (const id of ids) {
      memory.delete(id);
      try {
        options.storage().removeItem(start + id);
      } catch {
        // Then it was never there.
      }
    }
    changed();
  }

  async function sendMine(): Promise<void> {
    for (const { id, request } of list().filter(
      (one) => one.me === me && !one.refused,
    )) {
      if (!request) continue;
      try {
        await options.send(id, request);
        drop([id]);
      } catch (error) {
        const { status, detail } = (error ?? {}) as {
          status?: unknown;
          detail?: { code?: unknown };
        };
        // Nobody judged it.
        if (![404, 409, 422].includes(status as number)) return;
        const code = typeof detail?.code === "string" ? detail.code : "unknown";
        // Another page can have settled it meanwhile.
        if (list().some((one) => one.id === id))
          write({ id, me, request, refused: code });
        changed();
      }
    }
  }
  return {
    list,
    put(id: string, request: ReadingRequest): void {
      if (list().some((one) => one.id === id || same(one.request, request)))
        return;
      write({ id, me, request });
      changed();
    },
    /** The server or the store of this tablet has it now, perhaps under another key. */
    settled(id: string, request: ReadingRequest): void {
      drop(
        list()
          .filter((one) => one.id === id || same(one.request, request))
          .map((one) => one.id),
      );
    },
    forget: (id: string): void => drop([id]),
    /** Sends again what the signed-in person entered. */
    send(hurry = false): Promise<void> {
      if (!hurry && now() < next) return Promise.resolve();
      next = now() + AGAIN;
      sending ??= sendMine().finally(() => (sending = null));
      return sending;
    },
  };
}

/** Names each one, so that nobody settles another by mistake. */
export function mountUnsaved(
  root: HTMLElement,
  options: { unsaved: UnsavedList; me: string; canSettle: boolean },
) {
  const { unsaved, me } = options;
  const work = createWork(root, {
    render,
    look: async () => {},
    refusals: {},
    me,
  });
  const { el, mark, button } = work;
  work.add("unsaved");
  function render(): void {
    if (work.closed()) return;
    const found = unsaved.list();
    root.hidden = !found.length;
    work.part("unsaved", found, (card) => {
      card.className = found.length ? "dc-work-card" : "";
      if (!found.length) return;
      const note = el(
        "p",
        "dc-work-note dc-work-bad",
        "Nobody knows whether the server has the water readings below. No session starts and no loop is released in this browser until each one is settled. They are sent again when whoever entered them is signed in here and the server answers. If a value was above the limit, follow the procedure for unsafe water now.",
      );
      note.setAttribute("role", "alert");
      mark(note, "unsaved-note");
      card.appendChild(note);
      const rows = el("ul", "dc-work-list");
      for (const one of found) {
        const { request } = one;
        const what = request
          ? `Meter ${request.meter_id}: ${request.value} ${request.unit}, read ${new Date(request.captured_at).toLocaleString()}.`
          : "A reading that cannot be shown. Read every meter again.";
        const why = one.refused
          ? ` The server did not take it: ${fromCode(one.refused).toLowerCase()}. Read the meter again.`
          : "";
        const row = el("li", "dc-work-item", what + why);
        mark(row, "unsaved", one.id);
        // Its author has seen why it was refused. Anything else needs a manager.
        if (options.canSettle || (one.refused && one.me === me))
          row.appendChild(
            button(
              "This meter was read again and entered. Go on without this one",
              "settle-unsaved",
              one.id,
              () => unsaved.forget(one.id),
            ),
          );
        rows.appendChild(row);
      }
      card.appendChild(rows);
    });
  }
  render();
  return { render, close: work.close };
}
