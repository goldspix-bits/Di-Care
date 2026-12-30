import type { CopyShelf, Device, Row, Sealed, Shelf } from "./types.ts";

const done = (transaction: IDBTransaction): Promise<void> =>
  new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onabort = () =>
      reject(transaction.error ?? new Error("The entry was not stored"));
  });
const answer = <T>(request: IDBRequest<T>): Promise<T> =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

/** Opens the storage of this browser for one site. */
export async function openShelf(name: string): Promise<
  Shelf &
    CopyShelf & {
      proof: () => Promise<string>;
      watch: (act: () => void) => void;
    }
> {
  const opening = indexedDB.open(name, 1);
  opening.onupgradeneeded = () => {
    opening.result.createObjectStore("device");
    // The browser never gives a number twice, even after an entry was removed.
    opening.result
      .createObjectStore("entries", {
        keyPath: "sequence",
        autoIncrement: true,
      })
      .createIndex("event_id", "event_id", { unique: true });
  };
  const db = await answer(opening);
  db.onversionchange = () => db.close();
  // Tells the other pages of this browser, and not this one.
  const pages = new BroadcastChannel(name);

  async function write(
    store: "device" | "entries",
    act: (store: IDBObjectStore) => void,
    tell = store === "entries",
  ): Promise<void> {
    // Strict: it counts as saved only when it has reached the disk.
    const transaction = db.transaction(store, "readwrite", {
      durability: "strict",
    });
    const ended = done(transaction);
    act(transaction.objectStore(store));
    await ended;
    try {
      if (tell) pages.postMessage(null);
    } catch {
      // This page is closing. The entry is stored all the same.
    }
  }
  function find(
    store: IDBObjectStore,
    event_id: string,
    act: (cursor: IDBCursorWithValue) => void,
  ): void {
    const request = store.index("event_id").openCursor(event_id);
    request.onsuccess = () => {
      if (request.result) act(request.result);
    };
  }
  const device = async (): Promise<Device | null> =>
    (await answer<Device | undefined>(
      db.transaction("device").objectStore("device").get("this"),
    )) ?? null;

  return {
    device,
    begin: async (first) => {
      await write("device", (store) => {
        const request = store.get("this");
        request.onsuccess = () => {
          if (!request.result) store.put(first, "this");
        };
      });
      return (await device())!;
    },
    /** The secret by which the server knows this browser. It is made once. */
    proof: async () => {
      const bytes = crypto.getRandomValues(new Uint8Array(32));
      const fresh = [...bytes]
        .map((byte) => byte.toString(16).padStart(2, "0"))
        .join("");
      await write("device", (store) => {
        const request = store.get("proof");
        request.onsuccess = () => {
          if (!request.result) store.put(fresh, "proof");
        };
      });
      return answer<string>(
        db.transaction("device").objectStore("device").get("proof"),
      );
    },
    enrolled: () =>
      write("device", (store) => {
        const request = store.get("this");
        request.onsuccess = () =>
          store.put({ ...(request.result as Device), enrolled: true }, "this");
      }),
    stopped: () =>
      write("device", (store) => {
        const request = store.get("this");
        request.onsuccess = () =>
          store.put({ ...(request.result as Device), stopped: true }, "this");
      }),
    add: (row) =>
      write("entries", (store) =>
        store.add({ ...row, status: null, reason: null }),
      ),
    rows: () =>
      answer<Row[]>(db.transaction("entries").objectStore("entries").getAll()),
    settle: (event_id, status, reason) =>
      write("entries", (store) =>
        find(store, event_id, (cursor) =>
          cursor.update({ ...(cursor.value as Row), status, reason }),
        ),
      ),
    remove: (event_id) =>
      write("entries", (store) =>
        find(store, event_id, (cursor) => cursor.delete()),
      ),
    copy: async () =>
      (await answer<Sealed | undefined>(
        db.transaction("device").objectStore("device").get("copy"),
      )) ?? null,
    keepCopy: (copy) =>
      write(
        "device",
        (store) => (copy ? store.put(copy, "copy") : store.delete("copy")),
        true,
      ),
    facts: async () =>
      (await answer<Sealed | undefined>(
        db.transaction("device").objectStore("device").get("facts"),
      )) ?? null,
    keepFacts: (facts) =>
      write(
        "device",
        (store) => (facts ? store.put(facts, "facts") : store.delete("facts")),
        true,
      ),
    ask: async () => {
      const fresh = crypto.randomUUID();
      await write("device", (store) => {
        const request = store.get("asked");
        request.onsuccess = () => {
          if (!request.result) store.put(fresh, "asked");
        };
      });
      return answer<string>(
        db.transaction("device").objectStore("device").get("asked"),
      );
    },
    asked: async () =>
      (await answer<string | undefined>(
        db.transaction("device").objectStore("device").get("asked"),
      )) ?? null,
    forget: () =>
      write(
        "device",
        (store) => {
          store.delete("copy");
          store.delete("asked");
        },
        true,
      ),
    /** Calls `act` after another page of this browser changed the entries or the copy. */
    watch: (act) => {
      pages.onmessage = act;
    },
    close: () => {
      pages.close();
      db.close();
    },
  };
}
