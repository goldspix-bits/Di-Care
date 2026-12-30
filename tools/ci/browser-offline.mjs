// Two tablets lose their connection. What they saved survives a crash, belongs to
// its author, is encrypted, and reaches the server once.
import assert from "node:assert/strict";
import { chromium } from "./node_modules/playwright/index.mjs";
import { browser, control, open } from "./browser-open.mjs";

const HOME = "http://127.0.0.1:8765/";
const drill = JSON.parse(await control("/offline/prepare"));
const contexts = [];

const tablet = async (name) => {
  const context = await chromium.launchPersistentContext(`/tmp/tablet-${name}`, {
    headless: true,
    args: ["--no-sandbox"],
    viewport: { width: 768, height: 1024 },
    timezoneId: "Asia/Kolkata",
  });
  context.setDefaultTimeout(20000);
  contexts.push(context);
  const page = context.pages()[0] ?? (await context.newPage());
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  const says = (name) => at("tablet", name).waitFor();
  const tab = (name) => page.getByRole("button", { name, exact: true }).click();
  const signIn = async (person) => {
    // The provider may still know the last person.
    await context.clearCookies();
    await page.goto(HOME, { waitUntil: "networkidle" });
    const [popup] = await Promise.all([
      page.waitForEvent("popup"),
      page.getByRole("button", { name: "Sign in" }).click(),
    ]);
    await popup.locator("#username").fill(`${person}.demo`);
    await popup.locator("#password").fill(`demo-login-${person}`);
    await popup.locator("#kc-login").click();
    await page.getByRole("button", { name: new RegExp(`Entity ${drill.entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  };
  const setUp = async () => {
    await signIn("avery");
    await says("absent");
    await at("set-up").click();
    await says("ready");
    await tab("Sign out");
    await page.getByText("Session closed.").waitFor();
  };
  const read = async (value) => {
    await tab("Centre");
    await at("field-meter").fill(drill.meter);
    await at("field-value").fill(value);
    await at("field-unit").fill("ppm");
    await at("save-reading").click();
    await at("saved", "reading").getByText("Saved on this tablet, because no answer came").waitFor();
  };
  // Everything that needs the server happens before the connection is lost.
  const scan = async (booking, serial) => {
    await tab("Roster");
    await page.locator(`[data-booking-id="${booking}"]`).click();
    await at("roster-open-scan").click();
    await fill(serial);
  };
  // The connection is gone before anything was looked up.
  const scanInOutage = async (booking, serial) => {
    await context.setOffline(true);
    await at("scan-offline", booking).click();
    await page.getByRole("heading", { name: `Scan for ${booking}, patient SYN-` }).waitFor();
    await fill(serial, true);
  };
  const fill = async (serial, offline = false) => {
    await at("scan-recipe-select").locator("option").first().waitFor({ state: "attached" });
    await at("scan-serial-input").fill(serial);
    await page.keyboard.press("Enter");
    await at("scan-serial-view", serial.toUpperCase()).waitFor();
    await at("scan-lot-input").fill("LOT-OFF-TUBING");
    await page.keyboard.press("Enter");
    await at("scan-lot-match").waitFor();
    // Without a connection, somebody says which item it is.
    if (offline) {
      assert.equal(await at("scan-lot-match").inputValue(), "");
      assert.equal(await at("scan-add-component").isDisabled(), true);
      assert.doesNotMatch(await at("scan-serial-view").innerText(), /AVAILABLE/);
    }
    await at("scan-lot-match").selectOption(
      await at("scan-lot-match").locator('option:not([value=""])').first().getAttribute("value"),
    );
    await at("scan-component-qty").fill("1");
    await at("scan-add-component").click();
    await page.getByRole("button", { name: /lot LOT-OFF-TUBING$/ }).waitFor();
  };
  return { context, page, at, says, tab, signIn, setUp, read, scan, scanInOutage };
};

const stored = (page) =>
  page.evaluate(async () => {
    const answer = (request) =>
      new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
    const [{ name }] = (await indexedDB.databases()).filter((d) => d.name.startsWith("di-care/"));
    const db = await answer(indexedDB.open(name));
    const read = (store) => answer(db.transaction(store).objectStore(store).getAll());
    const [kept, rows] = [await read("device"), await read("entries")];
    const device = kept.find((one) => one.key);
    const copy = kept.find((one) => one.data);
    db.close();
    return {
      extractable: device.key.extractable,
      copy: copy ? new TextDecoder("latin1").decode(copy.data) : null,
      rows: rows.map((row) => ({ ...row, data: new TextDecoder("latin1").decode(row.data) })),
    };
  });

try {
  let one = await tablet("one");
  await one.setUp();
  await one.signIn("blair");
  await one.says("ready");

  // Another page of this browser hears of each change to the store.
  const beside = await one.context.newPage();
  await beside.goto(HOME, { waitUntil: "networkidle" });
  await beside.evaluate(async () => {
    const [{ name }] = (await indexedDB.databases()).filter((d) => d.name.startsWith("di-care/"));
    globalThis.pages = new BroadcastChannel(name);
    globalThis.heard = new Promise((resolve) => (globalThis.pages.onmessage = resolve));
  });

  // A reading above the limit, without a connection.
  await one.context.setOffline(true);
  await one.read("60");
  await one.says("waiting");
  await one.at("tablet", "waiting").getByText("No connection.").waitFor();
  // And this page hears of what another one changes.
  const change = (back) =>
    beside.evaluate(async (back) => {
      await Promise.race([
        globalThis.heard,
        new Promise((_, no) => setTimeout(() => no(new Error("No page told of a change")), 10000)),
      ]);
      const { pages } = globalThis;
      const answer = (request) =>
        new Promise((resolve, reject) => {
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        });
      const db = await answer(indexedDB.open(pages.name));
      const store = db.transaction("entries", "readwrite").objectStore("entries");
      if (back) await answer(store.add(globalThis.row));
      else {
        [globalThis.row] = await answer(store.getAll());
        await answer(store.delete(globalThis.row.sequence));
      }
      db.close();
      pages.postMessage(null);
    }, back);
  await change(false);
  await one.at("tablet", "ready").waitFor({ timeout: 4000 });
  await change(true);
  await one.at("tablet", "waiting").waitFor({ timeout: 4000 });
  await beside.close();
  await one.page.screenshot({ path: "/browser/shift-offline.png", fullPage: true });
  const kept = await stored(one.page);
  assert.equal(kept.extractable, false);
  assert.equal(kept.rows.length, 1);
  assert.ok(!JSON.stringify(kept.rows).includes(drill.meter));
  assert.equal(JSON.parse(await control("/offline/verify")).readings, 1);

  // The browser dies. Another person signs in first, then the author.
  const session = await one.context.newCDPSession(one.page);
  const died = one.context.waitForEvent("close");
  session.send("Browser.crash").catch(() => {});
  await died;
  one = await tablet("one");
  // Whoever releases the water saves nothing here, but must not trust it either.
  await control("/offline/swap");
  await one.signIn("avery");
  await one.tab("Centre");
  await one.at("start", "blocked").first().waitFor();
  assert.equal(await one.at("start", "allowed").count(), 0);
  await one.page.getByText("A water reading may wait on this tablet").first().waitFor();
  assert.equal(await one.page.locator('[data-loop$="/released"]').count(), 0);
  assert.equal(await one.at("release").isDisabled(), true);
  assert.equal(await one.at("tablet").count(), 0);
  assert.ok(!(await one.page.locator("body").innerText()).includes(drill.meter));
  await control("/offline/swap");
  await one.signIn("avery");
  await one.at("tablet", "others").getByText("1 from other people").waitFor();
  assert.ok(!(await one.page.locator("body").innerText()).includes(drill.meter));
  await one.signIn("blair");
  await one.says("ready");
  let server = JSON.parse(await control("/offline/verify"));
  assert.deepEqual([server.readings, server.holds], [2, 1]);
  assert.deepEqual(server.results, [["reading", "accepted", null]]);
  assert.equal((await stored(one.page)).rows.length, 0);

  // Both tablets use one dialyzer while neither can see the other.
  const two = await tablet("two");
  await two.setUp();
  await two.signIn("blair");
  await two.says("ready");
  const { copy } = await stored(one.page);
  assert.ok(copy.length > 500 && !copy.includes("SYN-O"));
  await one.scanInOutage("OFF-1", "syn-off-1");
  // Another patient in between, and the opened supplies are still there.
  for (const booking of ["OFF-3", "OFF-1"]) {
    await one.at("scan-offline", booking).click();
    await one.page.getByRole("heading", { name: `Scan for ${booking}, patient SYN-` }).waitFor();
  }
  await one.page.getByRole("button", { name: /lot LOT-OFF-TUBING$/ }).waitFor();
  await one.at("scan-serial-input").fill("syn-off-1");
  await one.page.keyboard.press("Enter");
  await one.at("scan-serial-view", "SYN-OFF-1").waitFor();
  await two.scan("OFF-2", "SYN-OFF-1");
  for (const { context, page, at, tab } of [one, two]) {
    await context.setOffline(true);
    await at("scan-submit").click();
    // Its kits come from the copy, so somebody says what was opened.
    if (page === one.page) await at("scan-copied-right").click();
    await at("scan-saved-here").waitFor();
    assert.equal(await at("scan-submit").isDisabled(), true);
    await tab("Centre");
    assert.equal(await page.locator("[data-unsent]").count(), 1);
  }
  // On this tablet, neither the session nor the dialyzer can be used again.
  await one.at("scan-offline", "OFF-3").waitFor();
  assert.equal(await one.at("scan-offline", "OFF-1").count(), 0);
  await one.at("scan-offline", "OFF-3").click();
  await one.page.getByRole("heading", { name: "Scan for OFF-3" }).waitFor();
  await one.at("scan-recipe-select").locator("option").first().waitFor({ state: "attached" });
  await one.at("scan-serial-input").fill("SYN-OFF-1");
  await one.page.keyboard.press("Enter");
  await one.page.getByText("currently in use").waitFor();
  await one.at("scan-serial-input").fill("SYN-OFF-9");
  await one.page.keyboard.press("Enter");
  await one.page.getByText("this tablet does not know this code").waitFor();
  await one.page.screenshot({ path: "/browser/shift-outage.png", fullPage: true });
  await one.tab("Centre");
  await two.context.setOffline(false);
  await two.says("ready");
  assert.equal(await two.at("attention").count(), 0);
  await one.context.setOffline(false);
  await one.at("attention").getByText("a review is open").waitFor();
  await one.at("dismiss").click();
  await one.at("attention").waitFor({ state: "detached" });

  // The server saved the use, but its answer is lost. The tablet finds that out.
  await two.scan("OFF-3", "SYN-OFF-2");
  let arrived;
  const seen = new Promise((resolve) => (arrived = resolve));
  await two.page.route("**/api/v1/sessions/*/uses", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const answer = await route.fetch();
    assert.equal(answer.status(), 201);
    await route.abort();
    arrived();
  });
  await two.at("scan-submit").click();
  await seen;
  await two.at("recorded-use-id").waitFor();
  assert.equal(await two.at("scan-saved-here").count(), 0);
  await two.says("ready");
  server = JSON.parse(await control("/offline/verify"));
  // It asks with the same number, and the server finds what it has. Nothing counts twice.
  assert.equal(server.uses, 2);
  assert.deepEqual(server.results.slice(1).map((row) => row.slice(0, 2)), [
    ["use", "accepted"],
    ["use", "contested"],
    ["use", "accepted"],
  ]);

  // A stopped tablet keeps nothing secret from its author, and changes nothing.
  await two.context.setOffline(true);
  await two.read("10");
  const code = await two.at("tablet-code").getAttribute("data-tablet-code");
  const desk = await open("avery");
  const desktop = (field, value) => desk.locator(`[data-${field}="${value}"]`);
  await desk.getByRole("button", { name: new RegExp(`Entity ${drill.entity}`) }).click();
  await desk.getByRole("button", { name: "Tablets", exact: true }).click();
  await desktop("choose", code).click();
  await desktop("field-stop-reason", "true").fill("Lost");
  await desktop("stop", code).click();
  await desktop("device", `${code}/stopped`).waitFor();
  assert.notEqual((await stored(two.page)).copy, null);
  await two.context.setOffline(false);
  await two.at("attention").getByText("a manager had stopped this tablet").waitFor();
  await two.page.waitForFunction(async () => {
    const [{ name }] = (await indexedDB.databases()).filter((d) => d.name.startsWith("di-care/"));
    const db = await new Promise((resolve) => {
      const request = indexedDB.open(name);
      request.onsuccess = () => resolve(request.result);
    });
    const copy = await new Promise((resolve) => {
      const request = db.transaction("device").objectStore("device").get("copy");
      request.onsuccess = () => resolve(request.result);
    });
    db.close();
    return copy === undefined;
  });
  await two.context.setOffline(true);
  await two.says("stopped");
  await desk.getByRole("button", { name: "Look again" }).click();
  await desktop("kept", "reading/device_revoked").waitFor();
  await desk.screenshot({ path: "/browser/tablets.png", fullPage: true });
  server = JSON.parse(await control("/offline/verify"));
  assert.equal(server.readings, 2);
  assert.deepEqual(server.results.at(-1), ["reading", "quarantined", "device_revoked"]);
} catch (error) {
  for (const context of contexts)
    for (const page of context.pages())
      console.error((await page.locator("body").innerText().catch(() => "")).slice(0, 3000));
  throw error;
} finally {
  for (const context of contexts) await context.close().catch(() => {});
  await browser.close();
}
console.log("Saved offline on two tablets, and each entry reached the server once.");
