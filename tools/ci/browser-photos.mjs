// A nurse sends photos of labels from an enrolled phone. The bot is a stand-in that
// reads made-up pictures. The rows are checked in tests/components/photos-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const drill = JSON.parse(await control("/photos/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${drill.entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    const tab = (label) => page.getByRole("button", { name: label, exact: true }).click();
    return { page, at, tab };
  };

  const nurse = await enter("avery");
  await nurse.tab("Roster");
  await nurse.at("roster-file").setInputFiles({
    name: "roster.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(drill.roster),
  });
  await nurse.at("roster-commit").click();
  await nurse.page.getByText("PHOTO-1").first().waitFor();
  await control("/photos/start");

  await nurse.tab("Photos");
  const phone = "+919800000001";
  const send = async (n) => {
    const answer = nurse.page.waitForResponse((r) => r.url().includes("/bot/messages"));
    await nurse.at("field-bot-photo").setInputFiles({
      name: `label-${n}.png`,
      mimeType: "image/png",
      buffer: Buffer.from(drill.labels[n], "base64"),
    });
    const { outcome } = await (await answer).json();
    await nurse.at("saved", "phone").waitFor();
    return outcome;
  };
  await nurse.at("field-sender").fill(phone);
  assert.equal(await send(0), "unknown_sender");

  const manager = await enter("blair");
  await manager.tab("Phones");
  await manager.at("field-number").fill(phone);
  await manager.at("field-person").fill(drill.nurse);
  await manager.at("enrol", "true").click();
  await manager.at("phone", "001/active").waitFor();

  const outcomes = [];
  for (let n = 0; n < 6; n++) outcomes.push(await send(n));
  assert.deepEqual(outcomes, [...Array(5).fill("admitted"), "over_limit"]);

  // The proposal is hard to read, so the nurse corrects it and picks the session.
  // The list is read again after each answer, so the last one can take a moment.
  await nurse.at("proposal", "label/bot").nth(4).waitFor();
  assert.equal(await nurse.at("proposal", "label/bot").count(), 5);
  const first = nurse.at("proposal", "label/bot").first();
  await first.getByText("hard to read, look closely").waitFor();
  await first.locator('[data-field-value-serial]').fill("SYN-PHOTO-X");
  await first.locator("[data-field-session]").selectOption({ index: 1 });
  await nurse.page.screenshot({ path: "/browser/photos.png", fullPage: true });
  await first.locator('[data-right="label"]').click();
  await nurse.page.getByRole("heading", { name: /^Scan for / }).waitFor();
  // It counts as entered by hand, never as a scan.
  await nurse.page.getByText("Manual (not counted as barcode)").waitFor({ state: "attached" });
  assert.ok(
    await nurse.page.evaluate(() =>
      [...document.querySelectorAll("input")].some((i) => i.value === "SYN-PHOTO-X"),
    ),
  );

  await manager.at("look", "true").click();
  await manager.at("messages", "over_limit/1").waitFor();
  await manager.page.screenshot({ path: "/browser/phones.png", fullPage: true });

  // A camera on a display is compared with the reading by hand, and never used.
  await nurse.page.getByRole("button", { name: "Camera trial", exact: true }).click();
  await nurse.at("camera", "ro-1/0/0/0").waitFor();
  await nurse.at("field-camera-photo", "ro-1").setInputFiles({
    name: "display.png",
    mimeType: "image/png",
    buffer: Buffer.from(drill.display, "base64"),
  });
  await nurse.at("camera", "ro-1/1/1/1").waitFor();
  await manager.tab("Camera trial");
  await manager.at("camera", "ro-1/1/1/1").waitFor();
  assert.equal(await manager.at("field-camera-photo").count(), 0);
  await manager.page.screenshot({ path: "/browser/camera.png", fullPage: true });
  await control("/photos/verify");
  console.log("Read five label photos in one hour, refused the sixth, and used none without a person.");
});
