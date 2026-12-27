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

test("a browser without this channel still works", () => {
  const tab = watchTabs(
    () => assert.fail(),
    () => {
      throw new Error("not here");
    },
  );
  tab.changed();
  tab.close();
});
