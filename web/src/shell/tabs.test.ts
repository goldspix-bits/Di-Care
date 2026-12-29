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

test("without a channel, the other tabs hear it through the browser's storage", () => {
  const heard: string[] = [];
  const kept = new Map<string, string>();
  const windows = ["one", "two"].map(() => new EventTarget());
  const tabs = windows.map((here, n) =>
    watchTabs(
      () => heard.push(String(n)),
      missing,
      () => ({
        localStorage: {
          setItem: (key: string, value: string) => {
            if (kept.get(key) === value) return;
            kept.set(key, value);
            // A browser tells every window but the own one.
            for (const other of windows)
              if (other !== here)
                other.dispatchEvent(
                  Object.assign(new Event("storage"), { key }),
                );
          },
        },
        addEventListener: here.addEventListener.bind(here),
        removeEventListener: here.removeEventListener.bind(here),
      }),
    ),
  );
  tabs[0]!.changed();
  tabs[0]!.changed();
  assert.deepEqual(heard, ["1", "1"]);
  windows[0]!.dispatchEvent(
    Object.assign(new Event("storage"), { key: "something-else" }),
  );
  tabs[1]!.close();
  tabs[0]!.changed();
  assert.equal(heard.length, 2);
});

test("a browser with neither still works", () => {
  const tab = watchTabs(() => assert.fail(), missing, missing);
  tab.changed();
  tab.close();
});
