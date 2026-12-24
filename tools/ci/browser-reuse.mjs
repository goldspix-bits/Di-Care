// Approve reuse with the real second factor, find a used dialyzer before the start, test
// it and discard another one. The rows are checked in tests/components/reuse-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";
import { confirmAsAvery } from "./browser-factor.mjs";

await run(async () => {
  const { entity } = JSON.parse(await control("/reuse/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    const tab = (name) => page.getByRole("button", { name, exact: true });
    return { page, at, tab };
  };

  // The medical director decides, and sees no patient.
  const director = await enter("avery");
  assert.equal(await director.tab("Roster").count(), 0);
  await director.tab("Dialyzers").click();
  await director.page.getByText("Every dialyzer is used once and then discarded.").waitFor();
  assert.equal(await director.at("field-test-serial").count(), 0);
  await director.at("field-decision-reason").fill("Permission seen");
  const [popup] = await Promise.all([
    director.page.waitForEvent("popup"),
    director.at("approve").click(),
  ]);
  await confirmAsAvery(popup);
  await director.at("saved", "policies").waitFor();
  await director.at("policy", "DZ-REUSE/in_force").waitFor();

  // The used dialyzer is stopped before the start, until its test has passed.
  const { next } = JSON.parse(await control("/reuse/treat"));
  const care = await enter("blair");
  const check = async (serial, answer, text) => {
    await care.tab("Roster").click();
    await care.at("session-id", next).click();
    await care.at("roster-dialyzer").fill(serial);
    await care.at("roster-dialyzer").press("Enter");
    await care.at("roster-dialyzer-answer", answer).getByText(text).waitFor();
  };
  await check("reuse-1", "stop", "no passed test after the cleaning");
  await care.tab("Dialyzers").click();
  assert.equal(await care.at("approve").count(), 0);
  await care.at("field-test-serial").fill("reuse-1");
  await care.at("field-test-volume").fill("92");
  for (const name of ["leak", "clear", "label"])
    await care.at(`field-test-${name}`).selectOption("yes");
  await care.at("field-test-evidence").fill("FORM-12");
  await care.at("test").click();
  await care.at("saved", "test").getByText("It is ready for use 2 of 3.").waitFor();
  await care.page.screenshot({ path: "/browser/dialyzers.png", fullPage: true });
  await check("REUSE-1", "ok", "use 2 of 3");

  await care.tab("Dialyzers").click();
  await care.at("field-discard-serial").fill("REUSE-2");
  await care.at("field-discard-reason").fill("Dropped on the floor");
  await care.at("discard").click();
  await care.at("saved", "discard").waitFor();
  await check("REUSE-2", "stop", "on hold or discarded");

  // The tested dialyzer clots during the session, and a new one takes its place.
  await care.at("session-id", next).click();
  await care.at("roster-confirm").check();
  await care.at("roster-start").click();
  await care.page.getByText("Started REUSE-2").waitFor();
  await care.at("roster-open-scan").click();
  await care.at("scan-recipe-select").locator("option").first().waitFor({ state: "attached" });
  const scan = async (serial) => {
    await care.at("scan-serial-input").fill(serial);
    await care.at("scan-serial-input").press("Enter");
    await care.at("scan-serial-view", serial).waitFor();
  };
  await scan("REUSE-1");
  await care.at("scan-lot-input").fill("LOT-TUBING-REUSE");
  await care.at("scan-lot-input").press("Enter");
  await care.at("scan-component-qty").fill("1");
  await care.at("scan-add-component").click();
  await care.at("scan-submit").click();
  await care.at("scan-replace").click();
  await scan("REUSE-3");
  await care.at("scan-replace-reason").fill("Clotted");
  await care.at("scan-submit").click();
  await care.at("scan-replacement", "REUSE-3").waitFor();
  await care.page.screenshot({ path: "/browser/replaced.png", fullPage: true });
  await control("/reuse/verify");
  console.log("Approved reuse, stopped an untested dialyzer before the start, discarded one, and replaced one during a session.");
});
