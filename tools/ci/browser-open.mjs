// Shared by the browser journeys: the control server and a signed-in page.
import { chromium } from "./node_modules/playwright/index.mjs";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";

export const control = async (path, method = "POST") => {
  const response = await fetch(`http://127.0.0.1:8767${path}`, { method });
  const body = await response.text();
  assert.equal(response.status, 200, `${path}: ${body}`);
  return body;
};

export const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });

// Avery's authenticator. The demo realm holds the same synthetic secret.
export const oneTimeCode = (step) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", "synthetic-otp-avery").update(counter).digest();
  const number = digest.readUInt32BE(digest[19] & 15) & 0x7fffffff;
  return String(number % 1000000).padStart(6, "0");
};

export const open = async (name, patience = 20000) => {
  const context = await browser.newContext({
    viewport: { width: 768, height: 1024 },
    timezoneId: "Asia/Kolkata",
  });
  context.setDefaultTimeout(20000);
  const page = await context.newPage();
  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle" });
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    page.getByRole("button", { name: "Sign in" }).click(),
  ]);
  await popup.locator("#username").fill(`${name}.demo`);
  await popup.locator("#password").fill(`demo-login-${name}`);
  await popup.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor({ timeout: patience });
  return page;
};

// Print what each page showed when a step failed.
export const run = async (journey) => {
  try {
    await journey();
  } catch (error) {
    for (const context of browser.contexts())
      for (const page of context.pages())
        console.error((await page.locator("body").innerText().catch(() => "")).slice(0, 3000));
    throw error;
  } finally {
    await browser.close();
  }
};
