import { chromium } from "./node_modules/playwright/index.mjs";
import assert from "node:assert/strict";
import net from "node:net";

for (const target of ["http://example.invalid/api/v1/me", "//example.invalid/api/v1/me"]) {
  const response = await new Promise((resolve, reject) => {
    const socket = net.connect(8765, "127.0.0.1", () => socket.write(`GET ${target} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nConnection: close\r\n\r\n`));
    let data = "";
    socket.on("data", (chunk) => { data += chunk; });
    socket.on("end", () => resolve(data));
    socket.on("error", reject);
  });
  assert.match(response, /^HTTP\/1\.1 400 /);
}

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
try {
  const context = await browser.newContext({ viewport: { width: 768, height: 1024 } });
  const page = await context.newPage();
  await page.clock.install();
  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle", timeout: 30000 });
  const [popup] = await Promise.all([page.waitForEvent("popup"), page.getByRole("button", { name: "Sign in" }).click()]);
  await popup.locator("#username").fill("avery.demo");
  await popup.locator("#password").fill("demo-login-avery");
  await popup.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor({ timeout: 30000 });
  const selectedResponse = page.waitForResponse((response) => response.url().endsWith("/api/v1/me/context") && response.request().method() === "POST");
  await page.getByRole("button", { name: /Site / }).first().click();
  const csrf = (await (await selectedResponse).json()).csrf;
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  const preview = await page.evaluate(async (token) => {
    const response = await fetch("/api/v1/rosters/preview", { method: "POST", credentials: "same-origin", headers: { "content-type": "text/csv", "x-csrf-token": token }, body: "source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\nbooking-1,00000000-0000-0000-0000-000000000003,2026-12-01,AM,synthetic-patient,dialysis,self\n" });
    return { status: response.status, body: await response.json() };
  }, csrf);
  assert.equal(preview.status, 200);
  assert.equal(preview.body.preview.expected, 1);
  assert.equal(preview.body.preview.accepted.length, 1);
  await page.getByText("Account ID: 6eab261a-6fc6-4779-bd00-000000000001", { exact: false }).waitFor();
  await page.screenshot({ path: "/browser/shell-workspace.png", fullPage: true });
  await page.evaluate(async () => {
    const shell = await import("/assets/shell/shell.js");
    shell.registerShellViews({
      mountRoster(root, operations) {
        const marker = document.createElement("p"); marker.textContent = "Preview pending"; root.append(marker);
        window.retainedPreview = operations.preview;
        window.previewOutcome = operations.preview("synthetic").then(() => "fulfilled", (error) => error.name);
        return () => { marker.remove(); };
      },
      mountScan() { return () => {}; },
    });
  });
  let previewCount = 0;
  let releasePreview;
  const heldPreview = new Promise((resolve) => { releasePreview = resolve; });
  let previewRequested;
  const previewStarted = new Promise((resolve) => { previewRequested = resolve; });
  await page.route("**/api/v1/rosters/preview", async (route) => {
    previewCount++;
    previewRequested();
    await heldPreview;
    await route.fulfill({ status: 200, json: { synthetic: true } }).catch(() => {});
  });
  // Registering an integration after initial render takes effect on the next workspace.
  await page.getByRole("button", { name: "Change site" }).click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor();
  await page.getByRole("button", { name: /Site / }).last().click();
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  await page.getByRole("button", { name: "Roster" }).click();
  await previewStarted;
  await page.evaluate(() => { window.oldPreview = window.retainedPreview; });
  await page.getByRole("button", { name: "Change site" }).click();
  releasePreview();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor();
  assert.equal(await page.evaluate(() => window.previewOutcome), "AbortError");
  assert.equal(await page.evaluate(() => window.retainedPreview("late").then(() => "fulfilled", (error) => error.name)), "AbortError");
  assert.equal(previewCount, 1);
  await page.getByRole("button", { name: /Site / }).last().click();
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  assert.equal(await page.evaluate(() => window.oldPreview("late-after-switch").then(() => "fulfilled", (error) => error.name)), "AbortError");
  assert.equal(previewCount, 1);
  await page.unroute("**/api/v1/rosters/preview");
  const staleStatus = await page.evaluate(async (oldToken) => (await fetch("/api/v1/rosters/preview", { method: "POST", credentials: "same-origin", headers: { "content-type": "text/csv", "x-csrf-token": oldToken }, body: "old" })).status, csrf);
  assert.equal(staleStatus, 403);
  const [secondPopup] = await Promise.all([page.waitForEvent("popup"), page.getByRole("button", { name: "Switch user" }).click()]);
  await secondPopup.waitForURL("http://oidc:8080/**");
  await secondPopup.waitForLoadState("domcontentloaded");
  if (!(await secondPopup.locator("#username").count())) {
    const restart = secondPopup.locator("#reset-login");
    if (await restart.count()) await restart.click();
    else {
      const alternate = secondPopup.getByText("Try another way", { exact: false });
      if (await alternate.count()) await alternate.first().click();
    }
  }
  await secondPopup.locator("#username").fill("blair.demo");
  await secondPopup.locator("#password").fill("demo-login-blair");
  await secondPopup.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor({ timeout: 30000 });
  await page.getByRole("button", { name: /Site / }).first().click();
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  await page.getByText("Account ID: 6eab261a-6fc6-4779-bd00-000000000002", { exact: false }).waitFor();
  await page.getByRole("button", { name: "Change site" }).click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor();
  await page.clock.fastForward("30:00");
  await page.getByText("Your session expired. Sign in again.").waitFor();
  await page.clock.setSystemTime(new Date());
  const [thirdPopup] = await Promise.all([page.waitForEvent("popup"), page.getByRole("button", { name: "Sign in" }).click()]);
  await thirdPopup.waitForURL("http://oidc:8080/**");
  await thirdPopup.waitForLoadState("domcontentloaded");
  if (!(await thirdPopup.locator("#username").count())) {
    const restart = thirdPopup.locator("#reset-login");
    if (await restart.count()) await restart.click();
    else {
      const alternate = thirdPopup.getByText("Try another way", { exact: false });
      if (await alternate.count()) await alternate.first().click();
    }
  }
  await thirdPopup.locator("#username").fill("blair.demo");
  await thirdPopup.locator("#password").fill("demo-login-blair");
  await thirdPopup.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor({ timeout: 30000 });
  await page.getByRole("button", { name: /Site / }).first().click();
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  const logoutResponse = page.waitForResponse((response) => response.url().endsWith("/api/v1/auth/logout") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Lock" }).click();
  assert.equal((await logoutResponse).status(), 204);
  await page.getByRole("button", { name: "Sign in" }).waitFor();
  assert.equal(await page.evaluate(async () => (await fetch("/api/v1/me", { credentials: "same-origin" })).status), 401);
  assert.equal(await page.getByText("Account ID:", { exact: false }).count(), 0);
  await page.keyboard.press("Tab");
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), "Sign in");
  assert.equal(await page.getByRole("heading", { name: "Care starts here" }).count(), 1);
  console.log("Synthetic browser login, context selection and logout passed");
} finally {
  await browser.close();
}
