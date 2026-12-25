// Open the view over all centres as the head office, and try it as a nurse. The
// figures themselves are checked in tests/components/network.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { places } = JSON.parse(await control("/network/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${places[0]}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    return page;
  };
  const statuses = (page, ...paths) =>
    page.evaluate(
      async (asked) =>
        Promise.all(asked.map(async (path) => (await fetch(`/api/v1/${path}`)).status)),
      paths,
    );
  const nurse = await enter("avery");
  assert.equal(await nurse.getByRole("button", { name: "All centres" }).count(), 0);
  assert.deepEqual(await statuses(nurse, "network"), [403]);

  const page = await enter("blair");
  const work = page.getByRole("navigation", { name: "Work" }).getByRole("button");
  assert.deepEqual(await work.allInnerTexts(), ["All centres"]);
  await work.first().click();
  await page.getByText("No centre has a booking in the last full week.").waitFor();
  await page.getByText("Nothing waits for anybody.").waitFor();
  const seen = await page.evaluate(async () => (await fetch("/api/v1/network")).json());
  assert.deepEqual(seen.centres.map((one) => one.entity_id).sort(), places);
  // Sums are all that this role can read.
  assert.deepEqual(
    await statuses(page, "network", "rosters?service_date=2026-01-01", "follow-ups", "digests", "audit"),
    [200, 403, 403, 403, 403],
  );
  await page.screenshot({ path: "/browser/network.png", fullPage: true });
  console.log("Compared two places as the head office, which can open nothing else.");
});
