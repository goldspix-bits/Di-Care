import type { ReadingRequest } from "../generated/client.ts";
import { createWork } from "../shell/work.js";
import { sameNumber } from "../shell/typed.js";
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
  // It was entered for this tablet, and only as one of its entries may it go out.
  tablet?: true;
  // Why the server did not take it. Then only a person can settle it.
  refused?: string;
};
type Place = Pick<
  Storage,
  "length" | "key" | "getItem" | "setItem" | "removeItem"
>;
/** Remembers that a reading was lost, where a full storage does not matter. */
export type Marks = {
  ids: () => string[];
  set: (id: string) => void;
  drop: (id: string) => void;
};
export type UnsavedOptions = {
  // One centre of one operator.
  name: string;
  me: string;
  // Every page of this browser sees it, and it is not the store that was full.
  storage: () => Place;
  marks: Marks;
  send: (one: Unsaved & { request: ReadingRequest }) => Promise<unknown>;
  changed: () => void;
  now?: () => number;
};
export type UnsavedList = ReturnType<typeof createUnsaved>;

const MARK = "di-care-unsaved.";
/**
 * One cookie for each reading that could not be written down. There is always room for
 * it, because nobody can sign in without cookies. It says nothing about the reading.
 */
export function cookieMarks(page: { cookie: string }, name: string): Marks {
  const rest = "Path=/; SameSite=Strict; Secure";
  return {
    ids: () =>
      page.cookie
        .split("; ")
        .filter((one) => one.startsWith(MARK) && one.endsWith(`=${name}`))
        .map((one) => one.slice(MARK.length, -name.length - 1)),
    set: (id) =>
      void (page.cookie = `${MARK}${id}=${name}; Max-Age=31536000; ${rest}`),
    drop: (id) => void (page.cookie = `${MARK}${id}=; Max-Age=0; ${rest}`),
  };
}

const AGAIN = 15_000;
// Room that is given up for a reading when the storage is full.
const SPARE = "di-care-unsaved-spare";
const ROOM = 20_000;
/** One measurement, whatever the spelling of its value. */
export const sameReading = (
  one: ReadingRequest | null,
  other: ReadingRequest,
): boolean =>
  one !== null &&
  one.meter_id === other.meter_id &&
  sameNumber(one.value, other.value) &&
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
      const { me: author, request, refused, tablet } = JSON.parse(text ?? "");
      if (typeof author === "string" && request?.meter_id)
        return {
          id,
          me: author,
          request,
          ...(tablet && { tablet }),
          ...(refused && { refused }),
        };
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
      // This browser keeps nothing, so only this page knows what it was.
    }
    for (const id of options.marks.ids())
      if (!found.has(id)) found.set(id, { id, me: "", request: null });
    return [...found.values()];
  }
  function write(one: Unsaved): void {
    memory.set(one.id, one);
    prepared();
  }
  /**
   * Whether this browser could keep one more reading. If not, one that is lost here
   * could not stop another page, so nothing may start at all.
   */
  function prepared(): boolean {
    try {
      const place = options.storage();
      for (const [id, { id: _, ...rest }] of memory) {
        const text = JSON.stringify(rest);
        try {
          place.setItem(start + id, text);
        } catch {
          place.removeItem(SPARE);
          place.setItem(start + id, text);
        }
        memory.delete(id);
        options.marks.drop(id);
      }
      if (place.getItem(SPARE) === null) place.setItem(SPARE, "-".repeat(ROOM));
      return true;
    } catch {
      // This page can be closed before there is room.
      for (const id of memory.keys()) options.marks.set(id);
      return false;
    }
  }
  function drop(ids: string[]): void {
    if (!ids.length) return;
    for (const id of ids) {
      memory.delete(id);
      options.marks.drop(id);
      try {
        options.storage().removeItem(start + id);
      } catch {
        // Then it was never there.
      }
    }
    changed();
  }

  async function sendMine(): Promise<void> {
    for (const one of list()) {
      const { id, request } = one;
      if (one.me !== me || one.refused || !request) continue;
      // Somebody can have settled it while another one was sent.
      if (list().every((other) => other.id !== id)) continue;
      try {
        await options.send({ ...one, request });
        drop([id]);
      } catch (error) {
        const { status, detail } = (error ?? {}) as {
          status?: unknown;
          detail?: { code?: unknown };
        };
        const code = typeof detail?.code === "string" ? detail.code : "unknown";
        // Nobody judged it.
        if (![404, 409, 422].includes(status as number)) continue;
        if (code === "session_changed") return;
        // Another page can have settled it meanwhile.
        if (list().some((other) => other.id === id))
          write({ ...one, refused: code });
        changed();
      }
    }
  }
  return {
    list,
    /** Whether one is open, or could get lost. */
    waits: (): boolean => !prepared() || list().length > 0,
    put(id: string, request: ReadingRequest, tablet = false): void {
      if (
        list().some((one) => one.id === id || sameReading(one.request, request))
      )
        return;
      write({ id, me, request, ...(tablet && { tablet }) });
      changed();
    },
    /** The server or the store of this tablet has it now, perhaps under another key. */
    settled(id: string, request: ReadingRequest): void {
      drop(
        list()
          .filter((one) => one.id === id || sameReading(one.request, request))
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
  options: {
    unsaved: UnsavedList;
    me: string;
    // A manager. Only who may see a reading can say that its meter was read again.
    canSettle: boolean;
    canSee: boolean;
  },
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
    const blind = !found.length && unsaved.waits();
    root.hidden = !found.length && !blind;
    work.part("unsaved", [found, blind], (card) => {
      card.className = root.hidden ? "" : "dc-work-card";
      if (blind) {
        const text =
          "This browser has no room to keep a water reading that does not arrive. No session starts and no loop is released here. Free some storage or use another tablet.";
        const alert = el("p", "dc-work-note dc-work-bad", text);
        alert.setAttribute("role", "alert");
        mark(alert, "unsaved-blind");
        card.appendChild(alert);
      }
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
        const seen = options.canSee || one.me === me;
        const what = !seen
          ? "A water reading that somebody else entered."
          : request
            ? `Meter ${request.meter_id}: ${request.value} ${request.unit}, read ${new Date(request.captured_at).toLocaleString()}.`
            : "A reading that cannot be shown. Read every meter again.";
        const why =
          one.refused && seen
            ? ` The server did not take it: ${fromCode(one.refused).toLowerCase()}. Read the meter again.`
            : "";
        const row = el("li", "dc-work-item", what + why);
        mark(row, "unsaved", one.id);
        // Its author has seen why it was refused. Anything else needs a manager.
        if ((options.canSettle && seen) || (one.refused && one.me === me))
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
