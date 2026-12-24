// A scanner fails in the ward. The depot sends a spare, a nurse tests it there, and the
// manager locks the broken one away. Runs after browser-moves.mjs, at the same places.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

const DEPOT = "00000000-0000-0000-0000-00000000001a";
const WARD = "00000000-0000-0000-0000-00000000001b";
// The pages use the time of the centre.
const local = (minutes) =>
  new Date(Date.now() + (330 + minutes) * 60_000).toISOString().slice(0, 16);

await run(async () => {
  const enter = async (name, entity) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    await page.getByRole("button", { name: "Devices", exact: true }).click();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    return { page, at };
  };
  const register = async ({ at }, tag, state) => {
    await at("field-new-tag").fill(tag);
    await at("field-new-kind").selectOption("scanner");
    await at("field-new-state").selectOption(state);
    await at("register", "true").click();
    await at("saved", "register").waitFor();
    await at("device-tag", `${tag}/${state}`).waitFor();
  };

  const manager = await enter("avery", WARD);
  await register(manager, "SC-WARD", "in_use");
  const store = await enter("avery", DEPOT);
  await register(store, "SC-SPARE", "spare");

  // The server saves the report, but its answer is lost.
  const nurse = await enter("blair", WARD);
  assert.equal(await nurse.at("register").count(), 0);
  let sent = 0;
  await nurse.page.route("**/api/v1/hardware/faults", async (route) => {
    if (sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await nurse.at("field-fault-tag").selectOption("SC-WARD");
  await nurse.at("field-fault-at").fill(local(-45));
  await nurse.at("field-fault-diagnosis").fill("Does not read");
  await nurse.at("report", "true").click();
  await nurse.at("unanswered", "fault").waitFor();
  await nurse.at("retry", "fault").click();
  await nurse.at("saved", "fault").waitFor();
  const broken = nurse.at("case", "SC-WARD");
  await broken.getByText("Nobody has taken it up yet.").waitFor();

  await store.at("hardware-refresh").click();
  await store.at("case", "SC-WARD").waitFor();
  await store.at("acknowledge", "SC-WARD").click();
  await store.at("case", "SC-WARD").getByText("Taken care of since").waitFor();
  await store.at("field-spare-sc-ward").selectOption("SC-SPARE");
  await store.at("field-courier-sc-ward").fill("Rider 7");
  await store.at("field-eta-sc-ward").fill(local(120));
  await store.at("replace", "SC-WARD").click();
  await store.page.getByText("SC-SPARE is on its way.").waitFor();
  await store.page.screenshot({ path: "/browser/devices.png", fullPage: true });

  // Nobody can call it replaced before the test.
  await nurse.at("hardware-refresh").click();
  await broken.getByText("SC-SPARE comes with Rider 7").waitFor();
  await nurse.at("tested", "SC-WARD").click();
  await nurse.page.getByText("Do each test with the replacement first.").waitFor();
  await nurse.at("test-scanned", "SC-WARD").click();
  await nurse.at("tested", "SC-WARD").click();
  await nurse.at("device-tag", "SC-SPARE/in_use").waitFor();

  await manager.at("hardware-refresh").click();
  await manager.at("quarantined", "SC-WARD").click();
  await manager.page.getByText("SC-WARD is settled.").waitFor();
  await control("/moves/devices");
  console.log("Reported one broken scanner once, replaced it from the depot and locked the old one away.");
});
