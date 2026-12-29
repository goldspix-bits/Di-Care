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
  const tell = (
    own: EventTarget,
    key: string,
    newValue: string | null = null,
  ): void => {
    for (const { target } of all)
      if (target !== own)
        target.dispatchEvent(
          Object.assign(new Event("storage"), { key, newValue }),
        );
  };
  const open = all.map(({ name, target }) => {
    const page = Object.assign(new EventTarget(), {
      visibilityState: "visible" as DocumentVisibilityState,
      focused: true,
      hasFocus: () => page.focused,
    });
    const tab = watchTabs(
      () => heard.push(name),
      missing,
      () => ({
        localStorage: {
          getItem: (key: string) => kept.get(key) ?? null,
          setItem: (key: string, value: string) => {
            if (store.full) throw new Error("QuotaExceededError");
            if (kept.get(key) === value) return;
            kept.set(key, value);
            tell(target, key, value);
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

test("without a channel, the other tabs hear it through the browser's storage", (t) => {
  t.mock.timers.enable({ apis: ["setInterval"] });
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
  // Then the mark is gone and cannot come back, so nobody would hear the next change.
  heard.length = 0;
  one!.page.focused = false;
  t.mock.timers.tick(1000);
  assert.deepEqual(heard, ["one"]);
  // With room again, everybody hears of each change once more.
  store.full = false;
  t.mock.timers.tick(1000);
  heard.length = 0;
  t.mock.timers.tick(1000);
  assert.deepEqual(heard, []);
  two!.tab.changed();
  assert.deepEqual(heard, ["one"]);
  heard.length = 0;
  for (const { tab } of open) tab.close();
  one!.tab.changed();
  assert.deepEqual(heard, []);
});

test("a page that nobody can tell takes itself down once somebody leaves it", (t) => {
  t.mock.timers.enable({ apis: ["setInterval"] });
  const heard: string[] = [];
  const shown = Object.assign(new EventTarget(), {
    visibilityState: "visible" as DocumentVisibilityState,
    focused: true,
    hasFocus: () => shown.focused,
  });
  const own = new EventTarget();
  const refuse = (): never => {
    throw new Error("SecurityError");
  };
  const tab = watchTabs(
    (alone) => heard.push(alone ? "left" : "told"),
    missing,
    () => ({
      localStorage: { getItem: refuse, setItem: refuse, removeItem: refuse },
      document: shown,
      addEventListener: own.addEventListener.bind(own),
      removeEventListener: own.removeEventListener.bind(own),
    }),
  );
  tab.changed();
  shown.dispatchEvent(new Event("visibilitychange"));
  t.mock.timers.tick(5000);
  assert.equal(heard.length, 0);
  const wasLeft = (): boolean => heard.splice(0).includes("left");
  shown.visibilityState = "hidden";
  shown.dispatchEvent(new Event("visibilitychange"));
  assert.equal(wasLeft(), true);
  shown.visibilityState = "visible";
  shown.dispatchEvent(new Event("visibilitychange"));
  assert.equal(wasLeft(), false);
  // Another window can be used while this one is still in sight.
  shown.focused = false;
  own.dispatchEvent(new Event("blur"));
  assert.equal(wasLeft(), true);
  // What a slow answer brings later is taken down as well.
  t.mock.timers.tick(1000);
  assert.equal(wasLeft(), true);
  shown.focused = true;
  t.mock.timers.tick(1000);
  assert.equal(wasLeft(), false);
  tab.close();
  shown.focused = false;
  own.dispatchEvent(new Event("blur"));
  shown.dispatchEvent(new Event("visibilitychange"));
  t.mock.timers.tick(5000);
  assert.equal(wasLeft(), false);
});
