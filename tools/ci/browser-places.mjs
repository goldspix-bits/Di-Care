// Approve a new centre with the real second factor, choose it by its name, change how
// it looks and take that back. The rows are checked in tests/components/places-ui.
import assert from "node:assert/strict";
import { control, oneTimeCode, open, run } from "./browser-open.mjs";

await run(async () => {
  await control("/places/prepare");
  const page = await open("avery");
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  const tab = () => page.getByRole("button", { name: "Setup", exact: true });
  const named = page.getByRole("button", { name: /South Centre/ });
  assert.equal(await named.count(), 0);
  await page.getByRole("button", { name: /Entity (people|0+-0000-0000-0000-0+17)$/ }).click();
  await tab().click();
  await at("place-request", "South Centre").waitFor();
  await at("field-place-decision").fill("Checked");

  // The provider takes each code once. Another journey may have used the present one.
  await page.waitForTimeout(30_500 - (Date.now() % 30_000));
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    at("place-approve", "South Centre").click(),
  ]);
  await popup.waitForURL("http://oidc:8080/**");
  const code = popup.locator("#otp");
  const password = popup.locator("#password");
  await code.or(password).first().waitFor();
  if (await password.count()) {
    if (await popup.locator("#username").isVisible())
      await popup.locator("#username").fill("avery.demo");
    await password.fill("demo-login-avery");
    await popup.locator("#kc-login").click();
    await code.waitFor();
  }
  await code.fill(oneTimeCode(Math.floor(Date.now() / 30000)));
  await popup.locator("#kc-login").click();
  await at("saved", "requests").waitFor();

  // The new centre can be chosen by its name at once.
  const chosen = await open("avery");
  await chosen.getByRole("button", { name: "South Centre · Site SOUTH · Entity SOUTH-CARE" }).click();
  await chosen.getByText("South Centre · Site SOUTH").waitFor();
  const there = (field, value) =>
    chosen.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  await chosen.getByRole("button", { name: "Setup", exact: true }).click();
  await there("edit").click();
  await there("field-brand-name").fill("South Kidney Care");
  await there("field-colour").fill("#5b2a86");
  await there("preview", "#5b2a86").getByText("South Kidney Care").waitFor();
  await there("save-look").click();
  await there("saved", "look").waitFor();
  const header = chosen.locator("header");
  assert.equal(await header.textContent(), "South Kidney Care");
  assert.equal(
    await header.evaluate((node) => getComputedStyle(node).backgroundColor),
    "rgb(91, 42, 134)",
  );
  await chosen.screenshot({ path: "/browser/setup.png", fullPage: true });
  await there("restore", "1").click();
  await there("saved", "history").waitFor();
  assert.equal(await header.textContent(), "Di-Care");
  await control("/places/verify");
  console.log("Made a centre with two people, chose it by name, and took back its look.");
});
