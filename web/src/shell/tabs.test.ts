import assert from "node:assert/strict";
import test from "node:test";

const { watchTabs } = await import("./tabs.ts");
const pause = () => new Promise((done) => setTimeout(done, 30));

test("every other tab hears of a change, and the own tab does not", async () => {
  const heard: string[] = [];
  const tabs = ["one", "two", "three"].map((name) =>
    watchTabs(() => heard.push(name)),
  );
  tabs[0]!.changed();
  await pause();
  assert.deepEqual(heard.sort(), ["three", "two"]);
  for (const tab of tabs) tab.close();
  tabs[1]!.changed();
  await pause();
  assert.equal(heard.length, 2);
});

const missing = (): never => {
  throw new Error("not here");
};

/** Windows that share one store, which can be full. */
function windows(names: string[]) {
  const kept = new Map<string, string>();
  const store = { full: false };
  const heard: string[] = [];
  const all = names.map((name) => ({ name, target: new EventTarget() }));
  // A browser tells every window but the own one.
  const tell = (own: EventTarget, key: string): void => {
    for (const { target } of all)
      if (target !== own)
        target.dispatchEvent(Object.assign(new Event("storage"), { key }));
  };
  const open = all.map(({ name, target }) => {
    const page = Object.assign(new EventTarget(), {
      visibilityState: "visible" as DocumentVisibilityState,
    });
    const tab = watchTabs(
      () => heard.push(name),
      missing,
      () => ({
        localStorage: {
          setItem: (key: string, value: string) => {
            if (store.full) throw new Error("QuotaExceededError");
            if (kept.get(key) === value) return;
            kept.set(key, value);
            tell(target, key);
          },
          removeItem: (key: string) => {
            if (kept.delete(key)) tell(target, key);
          },
        },
        document: page,
        addEventListener: target.addEventListener.bind(target),
        removeEventListener: target.removeEventListener.bind(target),
      }),
    );
    return { tab, page, target };
  });
  return { open, store, heard, tell };
}

test("without a channel, the other tabs hear it through the browser's storage", () => {
  const { open, store, heard, tell } = windows(["one", "two"]);
  const [one, two] = open;
  // Opening a page changes nothing for the others.
  assert.deepEqual(heard, []);
  tell(one!.target, "something-else");
  assert.deepEqual(heard, []);
  one!.tab.changed();
  assert.deepEqual([...new Set(heard)], ["two"]);
  // No room is needed to tell them.
  heard.length = 0;
  store.full = true;
  one!.tab.changed();
  assert.deepEqual([...new Set(heard)], ["two"]);
  heard.length = 0;
  two!.tab.close();
  one!.tab.changed();
  assert.deepEqual(heard, []);
});

test("a page that nobody can tell takes itself down when it is hidden", () => {
  const heard: string[] = [];
  const shown = Object.assign(new EventTarget(), {
    visibilityState: "visible" as DocumentVisibilityState,
  });
  const refuse = (): never => {
    throw new Error("SecurityError");
  };
  const tab = watchTabs(
    () => heard.push("left"),
    missing,
    () => ({
      localStorage: { setItem: refuse, removeItem: refuse },
      document: shown,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  );
  tab.changed();
  shown.dispatchEvent(new Event("visibilitychange"));
  assert.deepEqual(heard, []);
  shown.visibilityState = "hidden";
  shown.dispatchEvent(new Event("visibilitychange"));
  assert.deepEqual(heard, ["left"]);
  tab.close();
  shown.dispatchEvent(new Event("visibilitychange"));
  assert.equal(heard.length, 1);
});
