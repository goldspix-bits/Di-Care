// Records the answers of the running demonstration for the showcase page.
// Nothing is changed in the demonstration: every writing request is stopped here.
//   node tools/showcase/record.mjs <output folder> [login ...]
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";

const { chromium } = createRequire(
  resolve("web/package.json"),
)("playwright");
const ORIGIN = "http://127.0.0.1:8765";
const LOGINS = [
  "headoffice",
  "manager",
  "nurse",
  "technician",
  "warehouse",
  "checker",
  "billing",
  "approver",
  "medical",
  "water",
  "auditor",
  "admin",
];
// These sign somebody in or ask for something, and store no work.
const HARMLESS =
  /^\/api\/v1\/(auth\/(login|logout|unlock)|me\/context|questions)$/;
// It compares all centres, so each centre shows the same.
const ONE_PLACE = new Set(["headoffice"]);
const LEAVE = /sign out|lock|switch user|change site|camera|print|download/i;

const [out, ...only] = process.argv.slice(2);
if (!out) throw new Error("Name the output folder");
await mkdir(out, { recursive: true });
const browser = await chromium.launch({ channel: "chrome" });
const people = only.length ? only : LOGINS;
const settled = async (page, busy) => {
  const end = Date.now() + 15_000;
  let quiet = 0;
  while (quiet < 3 && Date.now() < end) {
    await page.waitForTimeout(80);
    quiet = busy.size ? 0 : quiet + 1;
  }
};

async function record(login) {
  const context = await browser.newContext({ locale: "en-IN" });
  const page = await context.newPage();
  const busy = new Set();
  const reading = [];
  const person = { now: Date.now(), answers: {}, places: [] };
  let store = person.answers;
  const stopped = new Set();
  await context.route("**/api/v1/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "GET" || HARMLESS.test(path))
      return route.continue();
    stopped.add(`${request.method()} ${path.replace(/[0-9a-f-]{36}/g, "*")}`);
    return route.fulfill({ status: 409, json: { detail: "Not recorded" } });
  });
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) busy.add(request);
  });
  page.on("requestfailed", (request) => busy.delete(request));
  page.on("response", (response) => {
    const request = response.request();
    const url = new URL(response.url());
    if (!url.pathname.startsWith("/api/v1/")) return;
    const into = store;
    reading.push(
      (async () => {
        const asks = url.pathname === "/api/v1/questions";
        if (request.method() !== "GET" && !asks) return;
        if (url.pathname.startsWith("/api/v1/auth/")) return;
        const key =
          (asks && request.method() === "POST"
            ? `POST ${request.postData()} `
            : "") +
          url.pathname +
          url.search;
        if (into[key]?.status < 400) return;
        const type = response.headers()["content-type"] ?? "";
        const body = await response.body().catch(() => Buffer.alloc(0));
        into[key] = {
          status: response.status(),
          type,
          ...(type.includes("json")
            ? { json: JSON.parse(body.toString("utf8") || "null") }
            : { base64: body.toString("base64") }),
        };
      })().finally(() => busy.delete(request)),
    );
  });

  await page.goto(ORIGIN);
  const opening = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const popup = await opening;
  await popup.locator("#username").fill(login);
  await popup.locator("#password").fill(`demo-login-${login}`);
  await popup.locator("#kc-login").click();
  const choices = page.locator(".choices button");
  await choices.first().waitFor({ timeout: 30_000 });
  await settled(page, busy);
  const names = await choices.allTextContents();
  const count = ONE_PLACE.has(login) ? 1 : names.length;
  const area = page.locator("main > section:not([aria-label])").first();
  for (let place = 0; place < count; place++) {
    if (place) {
      store = person.answers;
      await page.getByRole("button", { name: "Change site" }).click();
      await choices.first().waitFor();
    }
    store = {};
    const chosen = page.waitForRequest("**/api/v1/me/context");
    await choices.nth(place).click();
    const where = JSON.parse((await chosen).postData());
    const tabs = page.locator('nav[aria-label="Work"] button');
    await tabs.first().waitFor({ timeout: 30_000 });
    const labels = await tabs.allTextContents();
    for (const label of labels) {
      const open = async () => {
        await page
          .locator('nav[aria-label="Work"]')
          .getByRole("button", { name: label, exact: true })
          .click();
        await settled(page, busy);
      };
      await open();
      const done = new Set();
      // Each button that the view shows at first is pressed once.
      for (let step = 0; step < 60; step++) {
        const all = await area.locator("button:visible:enabled").all();
        let next;
        for (const [index, item] of all.entries()) {
          const text = ((await item.textContent()) ?? "").trim();
          const key = `${text}#${index}`;
          if (done.has(key) || done.has(`kind:${text}`) || LEAVE.test(text))
            continue;
          done.add(key);
          const same = [...done].filter((one) => one.startsWith(`${text}#`));
          if (same.length >= 12) done.add(`kind:${text}`);
          next = item;
          break;
        }
        if (!next) break;
        await next.click({ timeout: 1500 }).catch(() => {});
        await settled(page, busy);
      }
      await open();
      const selects = await area.locator("select:visible:enabled").count();
      for (let at = 0; at < selects; at++) {
        const select = area.locator("select:visible:enabled").nth(at);
        const values = await select
          .locator("option")
          .evaluateAll((all) => all.map((one) => one.value))
          .catch(() => []);
        for (const value of values.slice(0, 12)) {
          await select.selectOption(value, { timeout: 1000 }).catch(() => {});
          await settled(page, busy);
        }
      }
    }
    await Promise.all(reading.splice(0));
    const file = `${login}-${place}.json`;
    await writeFile(join(out, file), JSON.stringify(store));
    person.places.push({ name: names[place], where, file, labels });
    console.log(login, names[place], Object.keys(store).length, "answers");
  }
  await Promise.all(reading.splice(0));
  await writeFile(join(out, `${login}.json`), JSON.stringify(person));
  if (stopped.size) console.log(login, "stopped:", [...stopped].join(", "));
  await context.close();
}
// Three at a time.
const queue = [...people];
const failed = [];
await Promise.all(
  [0, 1, 2].map(async () => {
    for (let login; (login = queue.shift()); )
      await record(login).catch((error) => {
        failed.push(login);
        console.error(login, error);
      });
  }),
);
await browser.close();
if (failed.length) process.exitCode = 1;
