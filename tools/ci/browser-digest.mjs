// Read a weekly report from its address, on a tablet and a desktop: with the right
// person, another person, without a session and after the role ended.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const drill = JSON.parse(await control("/digest/prepare"));
  const reader = (page) => (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  const link = (id) => `http://127.0.0.1:8765/#report=${id}`;
  const signIn = async (page, name) => {
    const [popup] = await Promise.all([
      page.waitForEvent("popup"),
      page.getByRole("button", { name: "Sign in" }).click(),
    ]);
    // The provider may still know this person.
    const user = popup.locator("#username");
    await Promise.race([
      user.waitFor().catch(() => {}),
      page.getByRole("heading", { name: "Choose a site" }).waitFor(),
    ]);
    if (!popup.isClosed()) {
      await user.fill(`${name}.demo`);
      await popup.locator("#password").fill(`demo-login-${name}`);
      await popup.locator("#kc-login").click();
    }
    await page.getByRole("heading", { name: "Choose a site" }).waitFor();
  };
  const enter = (page, entity) =>
    page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
  const fits = async (page) => {
    const [content, view] = await page.evaluate(() => [
      document.documentElement.scrollWidth,
      document.documentElement.clientWidth,
    ]);
    assert.ok(content <= view, `${content} is wider than ${view}`);
  };

  // The first revision is opened by its address, before any sign-in.
  const page = await open("avery");
  const at = reader(page);
  await page.context().clearCookies();
  await page.goto("about:blank");
  await page.goto(link(drill.first));
  await page.getByText("Sign in to open the report.").waitFor();
  assert.equal(await at("report").count(), 0);
  await signIn(page, "avery");
  await enter(page, drill.entity);
  await at("report-open", drill.first).waitFor();
  await at("superseded").waitFor();
  await at("newer").focus();
  await page.keyboard.press("Enter");
  await at("report-open", drill.second).waitFor();
  assert.ok(page.url().endsWith(`#report=${drill.second}`));
  await at("stale").getByText("Billing comparisons").waitFor();
  await at("metric", "verified_coverage").getByText("1 of 3 (33.3%)").waitFor();

  // Evidence by keyboard, and back to the figure that it explains.
  const focused = () =>
    page.evaluate(() => {
      const { explain, evidence } = document.activeElement.dataset;
      return explain ?? evidence;
    });
  const press = async (field, value) => {
    await at(field, value).focus();
    await page.keyboard.press("Enter");
  };
  await press("explain", "metric/unverified_capture");
  await at("session", "WEEK-2/counted").waitFor();
  assert.deepEqual(
    (await at("session").evaluateAll((all) => all.map((one) => one.dataset.session))).sort(),
    ["WEEK-1/other", "WEEK-2/counted", "WEEK-3/other"],
  );
  assert.equal(await focused(), "metric/unverified_capture");
  await press("close-evidence");
  assert.equal(await focused(), "metric/unverified_capture");
  await at("case", "LOT-FILTERS").getByRole("button").focus();
  await page.keyboard.press("Enter");
  await at("line", "LOT-FILTERS").getByText("said 140, counted 128, difference -12").waitFor();

  // The document is the same revision.
  const [file] = await Promise.all([page.waitForEvent("download"), at("pdf").click()]);
  assert.equal(file.suggestedFilename(), `monday-digest-${drill.week}-r2.pdf`);
  assert.ok((await readFile(await file.path())).includes(drill.hash));
  await fits(page);
  await page.screenshot({ path: "/browser/report-tablet.png", fullPage: true });
  await page.setViewportSize({ width: 1440, height: 900 });
  await fits(page);
  await page.screenshot({ path: "/browser/report-desktop.png", fullPage: true });

  // A second tab of this browser changes the session. The first one takes its report
  // down at once, and its earlier session gets nothing more from the server.
  const tab = await page.context().newPage();
  await tab.goto("http://127.0.0.1:8765/");
  await signIn(tab, "avery");
  await page.getByText("used in another tab").waitFor();
  assert.equal(await at("report-open").count(), 0);
  assert.ok(!page.url().includes("report="));
  assert.ok(!(await page.locator("body").innerText()).includes("33.3%"));
  const old = await tab.evaluate(async () => {
    const answer = await fetch("/api/v1/me", { headers: { "x-session-view": "earlier" } });
    return [answer.status, (await answer.json()).code];
  });
  assert.deepEqual(old, [409, "session_changed"]);
  await enter(tab, drill.entity);
  await tab.getByRole("button", { name: "Weekly report" }).waitFor();
  await tab.close();
  await signIn(page, "avery");
  await enter(page, drill.entity);
  await page.getByRole("button", { name: "Weekly report" }).waitFor();

  // Another person on the same screen starts without the address and the report.
  await page.context().clearCookies({ domain: "oidc" });
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    page.getByRole("button", { name: "Switch user" }).click(),
  ]);
  assert.ok(!page.url().includes("report="));
  assert.equal(await at("report-open").count(), 0);
  await popup.locator("#username").fill("blair.demo");
  await popup.locator("#password").fill("demo-login-blair");
  await popup.locator("#kc-login").click();
  await page.getByRole("heading", { name: "Choose a site" }).waitFor();
  // Blair is a manager here, but this report was never sent to Blair.
  await enter(page, "00000000-0000-0000-0000-000000000b72");
  await page.getByRole("button", { name: "Weekly report" }).waitFor();
  await page.goto(link(drill.second));
  await at("report-problem").getByText("not in your inbox here").waitFor();
  const body = await page.locator("body").innerText();
  assert.ok(!body.includes("33.3%") && !body.includes("LOT-FILTERS"));
  assert.equal(await at("pdf").count(), 0);
  const direct = await page.evaluate(
    async (id) => (await fetch(`/api/v1/digests/${id}/pdf`)).status,
    drill.second,
  );
  assert.equal(direct, 404);

  // A session that ended on the server closes the report at the next question.
  const second = await open("avery");
  const seen = reader(second);
  await enter(second, drill.entity);
  await second.getByRole("button", { name: "Weekly report" }).click();
  await seen("report-open", drill.second).waitFor();

  // A machine drafts a text from the report. It counts after a person approved it.
  await seen("text-draft").click();
  await seen("briefing", "open").waitFor();
  assert.ok((await seen("sentence", "fact").count()) > 2);
  await seen("sentence", "guess").getByText("Only a guess").waitFor();
  await seen("field-why-text").fill("Compared with the report");
  await seen("text-approve").click();
  await seen("briefing", "approve").waitFor();
  await second.screenshot({ path: "/browser/briefing.png", fullPage: true });

  // A question gets its figure from the same report, or no figure at all.
  await second.getByRole("button", { name: "Questions", exact: true }).click();
  await seen("question", "2").click();
  await seen("answer", "clarify/scan_coverage").waitFor();
  await seen("week", drill.week).click();
  await seen("answer", "answered/scan_coverage").waitFor();
  await second.getByText("1 of 3 sessions, 33.3%").waitFor();
  await second.screenshot({ path: "/browser/questions.png", fullPage: true });
  await seen("field-question").fill("Which patients are ill?");
  await seen("ask").click();
  await seen("answer", "declined/none").waitFor();
  await seen("question", "2").click();
  await seen("week", drill.week).click();
  await seen("open-screen").click();
  await seen("report-open", drill.second).waitFor();

  const cookies = await second.context().cookies();
  await second.context().clearCookies();
  await seen("pdf").click();
  await seen("report-problem").getByText("Your session ended").waitFor();
  assert.equal(await seen("report-open").count(), 0);
  assert.equal(await seen("report").count(), 0);

  // The same after the role ended, while the session goes on.
  await second.context().addCookies(cookies);
  await seen("refresh").click();
  await seen("report-open", drill.second).waitFor();
  await control("/digest/end_role");
  await seen("explain", "metric/verified_coverage").click();
  await seen("report-problem").waitFor();
  assert.equal(await seen("report-open").count(), 0);
  assert.equal(await seen("session").count(), 0);
  await seen("refresh").click();
  await seen("list-problem").waitFor();
  assert.equal(await seen("report").count(), 0);
  console.log("Read one weekly report by its address, and closed it to everybody else.");
});
