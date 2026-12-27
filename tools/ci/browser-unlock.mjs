// A nurse unlocks a shared tablet with a short code. It locks itself when nobody uses it.
// Runs after browser-offline.mjs, at the same centre and with a tablet of its own.
import assert from "node:assert/strict";
import { browser, run } from "./browser-open.mjs";

const ENTITY = "00000000-0000-0000-0000-000000000b9a";
const CODE = "271828";

await run(async () => {
  const context = await browser.newContext({ viewport: { width: 768, height: 1024 } });
  context.setDefaultTimeout(20000);
  const page = await context.newPage();
  await page.clock.install();
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  const press = (name) => page.getByRole("button", { name, exact: true }).click();
  const working = () => page.getByRole("heading", { name: "Your workspace" }).waitFor();
  const signIn = async (person) => {
    // The provider may still know the last person. The tablet keeps its own cookies.
    // Clearing takes every cookie away for a moment, also from a sign-out on its way.
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
    await context.clearCookies({ domain: "oidc" });
    const [popup] = await Promise.all([page.waitForEvent("popup"), press("Sign in")]);
    await popup.locator("#username").fill(`${person}.demo`);
    await popup.locator("#password").fill(`demo-login-${person}`);
    await popup.locator("#kc-login").click();
    await page.getByRole("button", { name: new RegExp(`Entity ${ENTITY}`) }).click();
    await working();
  };
  const enter = async (code) => {
    await at("person", "Blair").click();
    await at("field-code").fill(code);
    await at("unlock").click();
  };

  // A tablet that nobody set up takes no codes.
  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle" });
  await signIn("blair");
  await at("tablet", "absent").waitFor();
  assert.equal(await at("choose-code").count(), 0);
  await press("Sign out");
  await signIn("avery");
  await at("set-up").click();
  await at("tablet", "ready").waitFor();
  await press("Sign out");

  await signIn("blair");
  await at("choose-code").click();
  await at("field-code-name").fill("Blair");
  for (const field of ["new", "again"]) await at(`field-code-${field}`).fill(CODE);
  await at("save-code").click();
  await at("saved", "code").waitFor();
  await press("Lock");
  await enter("314159");
  await at("refused", "unlock").waitFor();
  await page.screenshot({ path: "/browser/unlock.png", fullPage: true });
  await enter(CODE);
  await working();
  await page.getByText("Blair · Account ID").waitFor();
  await press("Roster");

  // Nobody touches it for five minutes.
  await page.clock.fastForward("05:01");
  await page.getByText("Locked, because nobody used it for five minutes.").waitFor();
  await enter(CODE);
  await working();
  // Whoever signs out takes the code along.
  await press("Sign out");
  await page.getByText("Session closed.").waitFor();
  assert.deepEqual(
    await page.evaluate(async () => (await fetch("/api/v1/auth/unlock")).json()),
    [],
  );
  console.log("Unlocked a shared tablet with a short code, and locked it when nobody used it.");
});
