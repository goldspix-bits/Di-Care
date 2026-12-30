// From a missing reading to a hold, the patient on the loop, and a release on the
// screen with the real second factor. Checked in tests/components/release-drill.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";
import { confirmAsAvery } from "./browser-factor.mjs";

await run(async () => {
  const { entity, meter, loop } = JSON.parse(await control("/water/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("button", { name: "Centre", exact: true }).click();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    return { page, at };
  };
  const nurse = await enter("blair");
  const read = async (value, unit = "ppm") => {
    await nurse.at("field-meter").fill(meter);
    await nurse.at("field-value").fill(value);
    await nurse.at("field-unit").fill(unit);
    const saved = nurse.page.waitForResponse((r) => r.url().endsWith("/api/v1/readings"));
    await nurse.at("save-reading").click();
    assert.equal((await saved).status(), 201);
  };

  // The release is valid, but nobody has read the meter yet.
  await nurse.at("check", "tds/missing").waitFor();
  await nurse.at("start", "blocked").waitFor();
  await read("12");
  await nurse.at("start", "allowed").waitFor();
  await control("/water/start");

  // Unusable, so nothing is known about the water until somebody reads again.
  await read("5000", "mg/l");
  await nurse.at("check", "tds/review").waitFor();
  await nurse.at("start", "blocked").waitFor();
  await nurse.at("on-loop", "WAT-1").waitFor();
  assert.equal(await nurse.at("hold").count(), 0);
  await read("12");
  await nurse.at("start", "allowed").waitFor();

  // Above the limit. The banner names the patient to go to.
  await read("60");
  await nurse.at("hold", loop).waitFor();
  await nurse.at("hold", loop).getByText("patient SYN-W1, booking WAT-1").waitFor();
  // The next reading only counts for a release some minutes later.
  await control("/water/wait");
  await read("12");
  await nurse.at("check", "tds/read").waitFor();
  await nurse.at("start", "blocked").waitFor();
  assert.equal(await nurse.at("release").count(), 0);
  await nurse.page.screenshot({ path: "/browser/water-hold.png", fullPage: true });

  // The person who releases sees the readings, and no patient.
  const lead = await enter("avery");
  await lead.at("check", "tds/read").waitFor();
  assert.equal(await lead.page.getByText("SYN-W1").count(), 0);
  await lead.at(`field-release-reason-${loop}`).fill("Lab check");
  const [popup] = await Promise.all([
    lead.page.waitForEvent("popup"),
    lead.at("release", loop).click(),
  ]);
  await confirmAsAvery(popup);
  await lead.at("saved", "loops").waitFor();
  await lead.page.screenshot({ path: "/browser/water-release.png", fullPage: true });
  await nurse.at("start", "allowed").waitFor();
  assert.equal(await nurse.at("hold").count(), 0);

  await control("/water/verify");
  console.log("Stopped one loop, named its patient, and released it on the screen.");
});
