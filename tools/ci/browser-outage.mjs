// The connection is lost. A tablet that was set up opens again, takes a short code, and
// records work. Later it sends everything, and a manager compares the paper sheet.
// Runs after browser-offline.mjs, at the same centre and with a tablet of its own.
import assert from "node:assert/strict";
import { browser, control, run } from "./browser-open.mjs";

const ENTITY = "00000000-0000-0000-0000-000000000b9a";
const CODE = "271828";

await run(async () => {
  const context = await browser.newContext({ viewport: { width: 768, height: 1024 } });
  context.setDefaultTimeout(20000);
  const page = await context.newPage();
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
  const enter = async (code, tab = page) => {
    await tab.locator('[data-person="Blair"]').click();
    await tab.locator("[data-field-code]").fill(code);
    await tab.locator("[data-unlock]").click();
  };

  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle" });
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

  // The connection is lost. Even after a restart the page opens and takes the code.
  await page.waitForFunction(async () =>
    Boolean(await (await caches.open("di-care-page")).match("/assets/main.js")),
  );
  await press("Lock");
  const listed = page.waitForResponse((answer) => /\/copy$/.test(answer.url()));
  await enter(CODE);
  await working();
  assert.equal((await listed).status(), 200);
  // The list holds names, so the tablet proves which one it is, also when idle.
  const sent = await (await listed).request().allHeaders();
  assert.match(sent["x-device-proof"], /^[\w-]{32,}$/);
  await at("tablet", "ready").waitFor();
  const before = JSON.parse(await control("/offline/verify"));
  // Playwright's switch does not reach the service worker, so cut its network as well.
  const connected = async (on) => {
    await context.setOffline(!on);
    const [worker] = context.serviceWorkers();
    await worker.evaluate((yes) => {
      self.network ??= self.fetch;
      self.fetch = yes ? self.network : () => Promise.reject(new TypeError("No network"));
    }, on);
  };
  await connected(false);
  await press("Lock");
  await page.getByText("No connection. You can go on with your code").waitFor();
  await page.reload();
  await page.getByText("No connection. You can go on with your code").waitFor();
  // This page came from the tablet. Nobody answers for anything else.
  assert.equal(
    await page.evaluate(() =>
      fetch("/assets/not-there.js").then(
        () => "answered",
        () => "nobody",
      ),
    ),
    "nobody",
  );
  await enter("314159");
  await at("refused", "unlock").waitFor();
  await enter(CODE);
  await page.getByRole("heading", { name: "Working without a connection" }).waitFor();
  await page.getByText("Start no treatment here.").waitFor();
  const local = (hours) =>
    page.evaluate((ago) => {
      const at = new Date(Date.now() - ago * 3_600_000);
      return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 19).replace(/:00$/, "");
    }, hours);
  await at("field-outage-meter").selectOption({ index: 1 });
  await at("field-outage-value").fill("12");
  await at("outage-reading", "true").click();
  await at("saved", "outage-reading").waitFor();
  await at("field-outage-session").selectOption({ index: 1 });
  await at("field-outage-ended").fill(await local(0));
  await at("outage-finish", "true").click();
  await at("saved", "outage-finish").waitFor();
  await at("field-paper-session").selectOption({ index: 1 });
  await at("field-paper-station").selectOption({ index: 1 });
  await at("field-paper-sheet").fill("SHEET-1");
  await at("field-paper-from").fill(await local(5));
  await at("field-paper-to").fill(await local(1));
  await at("outage-paper", "true").click();
  await at("saved", "outage-paper").waitFor();
  assert.equal(await page.locator("[data-unsent]").count(), 3);
  await page.screenshot({ path: "/browser/outage.png", fullPage: true });
  assert.deepEqual(JSON.parse(await control("/offline/verify")), before);
  // Somebody signs in through another tab of this tablet. The names go at once.
  const other = await context.newPage();
  await other.goto(page.url());
  // Also without a connection: they unlock what the tablet holds.
  await other.getByText("No connection. You can go on with your code").waitFor();
  await enter(CODE, other);
  await other.getByRole("heading", { name: "Working without a connection" }).waitFor();
  await page.getByText("This browser was used in another tab.").waitFor();
  assert.equal(await at("field-outage-session").count(), 0);
  // A code that waits in the field here is gone after somebody else came in there.
  const again = async () => {
    await other.getByRole("button", { name: "Lock", exact: true }).click();
    await other.getByText("No connection. You can go on with your code").waitFor();
    await enter(CODE, other);
  };
  await page.getByText("No connection. You can go on with your code").waitFor();
  await page.locator('[data-person="Blair"]').click();
  await at("field-code").fill(CODE);
  await again();
  await at("field-code").waitFor({ state: "detached" });
  // Once a check has ended, the count of wrong codes is back at zero.
  const settled = async (tab) => {
    await tab.waitForFunction(async () => {
      const answer = (request) =>
        new Promise((resolve, reject) => {
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        });
      const db = await answer(indexedDB.open("di-care-people"));
      const people = await answer(db.transaction("people").objectStore("people").getAll());
      db.close();
      return globalThis.answered && people.every((one) => one.wrong === 0);
    });
    await tab.waitForTimeout(300);
  };
  // A code that is still checked here opens nothing after somebody else came in there.
  await page.getByText("No connection. You can go on with your code").waitFor();
  await page.evaluate(() => {
    const { subtle } = crypto;
    const wait = new Promise((resolve) => (globalThis.checked = resolve));
    for (const name of ["deriveBits", "deriveKey", "digest"]) {
      const act = subtle[name].bind(subtle);
      subtle[name] = async (...given) => {
        globalThis.checking = true;
        await wait;
        const found = await act(...given);
        globalThis.answered = true;
        return found;
      };
    }
  });
  await enter(CODE);
  await page.waitForFunction(() => globalThis.checking);
  await again();
  const there = other.getByRole("heading", { name: "Working without a connection" });
  await there.waitFor();
  await page.evaluate(() => globalThis.checked());
  await settled(page);
  assert.equal(await there.count(), 1);
  assert.equal(
    await page.getByRole("heading", { name: "Working without a connection" }).count(),
    0,
  );
  await page.getByText("This browser was used in another tab.").waitFor();
  await other.close();
  // Where no page can tell another one, leaving the window drops the check as well.
  const alone = await context.newPage();
  await alone.addInitScript(() => {
    delete globalThis.BroadcastChannel;
    Storage.prototype.setItem = () => {
      throw new Error("No room");
    };
    Storage.prototype.getItem = () => null;
    const act = crypto.subtle.deriveBits.bind(crypto.subtle);
    crypto.subtle.deriveBits = async (...given) => {
      globalThis.checking = true;
      await new Promise((resolve) => (globalThis.checked = resolve));
      const found = await act(...given);
      globalThis.answered = true;
      return found;
    };
  });
  await alone.goto(page.url());
  await alone.getByText("No connection. You can go on with your code").waitFor();
  await enter(CODE, alone);
  await alone.waitForFunction(() => globalThis.checking);
  await alone.evaluate(() => {
    document.hasFocus = () => false;
    globalThis.dispatchEvent(new Event("blur"));
    document.hasFocus = () => true;
    globalThis.checked();
  });
  await settled(alone);
  await alone.getByText("This browser was used in another tab.").waitFor();
  assert.equal(
    await alone.getByRole("heading", { name: "Working without a connection" }).count(),
    0,
  );
  await alone.close();
  await page.getByText("No connection. You can go on with your code").waitFor();
  await enter(CODE);
  await page.getByRole("heading", { name: "Working without a connection" }).waitFor();
  await page.locator("[data-unsent]").first().waitFor();
  assert.equal(await page.locator("[data-unsent]").count(), 3);
  await connected(true);
  await press("Unlock and send");
  await enter(CODE);
  await working();
  await at("tablet", "ready").waitFor();
  assert.equal(await at("attention").count(), 0);
  const after = JSON.parse(await control("/offline/verify"));
  assert.deepEqual(
    [after.readings - before.readings, after.papers, after.ended - before.ended],
    [1, 1, 2],
  );
  await press("Sign out");
  await page.getByText("Session closed.").waitFor();

  // The manager compares the sheet.
  await signIn("avery");
  await press("Paper sheets");
  await at("field-sheet-sheet-1").fill("Same times and water log");
  await at("sheet-confirm", "SHEET-1").click();
  await at("verdict", "confirmed").waitFor();
  await page.screenshot({ path: "/browser/paper.png", fullPage: true });
  // A new sign-in ends the session of this browser, also if nobody finishes it.
  const later = await context.newPage();
  await later.goto(page.url());
  const [popup] = await Promise.all([
    later.waitForEvent("popup"),
    later.getByRole("button", { name: "Sign in", exact: true }).click(),
  ]);
  await page.getByText("This browser was used in another tab.").waitFor();
  await popup.close();
  await later.getByText("Sign in did not finish.").waitFor();
  console.log("Worked through an outage on a locked tablet, and compared its paper sheet.");
});
