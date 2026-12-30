// Work the clinical part of one synthetic shift with the real screens.
// The bookings and totals are described in tests/components/journey/README.md.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

const { day, roster, meter } = JSON.parse(await control("/shift", "GET"));

await run(async () => {
  const page = await open("avery");
  await page.getByRole("button", { name: /Entity 0/ }).click();
  await page.getByRole("button", { name: "Roster", exact: true }).click();
  const at = (name) => page.locator(`[data-${name}]`);
  const says = (text) => page.getByText(text).first().waitFor();
  const refresh = async () => {
    const loaded = page.waitForResponse((r) => r.url().includes("/api/v1/rosters?"));
    await at("roster-refresh").click();
    await loaded;
    await page.getByRole("button", { name: "Refresh", exact: true }).waitFor();
  };
  // The server does the work, but its answer never arrives.
  const loseNextReply = async (pattern) => {
    let lost = 0;
    await page.route(pattern, async (route) => {
      if (route.request().method() !== "POST" || lost++) return route.continue();
      const response = await route.fetch();
      assert.equal(response.status(), 201);
      return route.abort();
    });
    return async () => {
      assert.ok(lost >= 1);
      await page.unroute(pattern);
    };
  };

  // Every usable button must be readable, whatever style it inherits.
  const readable = async (view = page) => {
    const faint = await view.locator("button:enabled").evaluateAll((nodes) => {
      const light = (color) => {
        const parts = color.match(/[\d.]+/g).map(Number);
        const [r, g, b] = parts.slice(0, 3).map((value) => {
          const part = value / 255;
          return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      return nodes
        .filter((node) => {
          const style = getComputedStyle(node);
          const [a, b] = [light(style.color), light(style.backgroundColor)];
          return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) < 4.5;
        })
        .map((node) => node.textContent);
    });
    assert.deepEqual(faint, []);
  };

  // A file for another site offers nothing to save. The corrected one is saved twice.
  const upload = (content) =>
    at("roster-file").setInputFiles({
      name: "roster.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(content),
    });
  await upload(roster.replaceAll("000000000003", "000000000004"));
  await at("roster-rejected").waitFor();
  assert.equal(await at("roster-commit").isDisabled(), true);
  await upload(roster);
  await page.locator('[data-stat-accepted="6"]').waitFor();
  for (let i = 0; i < 2; i++) {
    const saved = page.waitForResponse((r) => r.url().includes("/rosters/commit"));
    await at("roster-commit").click();
    assert.ok((await saved).ok());
    await says("Committed 6 booking(s)");
    await page.getByRole("button", { name: "Refresh", exact: true }).waitFor();
  }
  assert.equal(await at("session-id").count(), 6);
  await readable();

  const choose = async (n) => {
    const item = page.locator(`[data-booking-id="SHIFT-${n}"]`);
    await item.click();
    assert.equal(await item.getAttribute("aria-selected"), "true");
  };
  const start = async (n) => {
    await choose(n);
    assert.equal(await at("roster-confirm").isChecked(), false);
    assert.equal(await at("roster-start").isDisabled(), true);
    await at("roster-confirm").check();
    await at("roster-start").click();
  };

  // Nobody has read the meter, so the valid release is not enough.
  const waterReading = async () => {
    await page.getByRole("button", { name: "Centre", exact: true }).click();
    await at("field-meter").fill(meter);
    await at("field-value").fill("12");
    await at("field-unit").fill("ppm");
    await at("save-reading").click();
    await page.locator('[data-start="allowed"]').waitFor();
    await page.getByRole("button", { name: "Roster", exact: true }).click();
    await page.locator('[data-booking-id="SHIFT-1"]').waitFor();
  };
  await page.locator('[data-loop-readiness="stale"]').waitFor();
  assert.equal(await at("roster-start").isDisabled(), true);
  await waterReading();
  await page.locator('[data-loop-readiness="released"]').waitFor();

  // The hold arrives after the screen last looked. The server still refuses.
  await control("/loop/held");
  await start(1);
  await at("roster-action-error").waitFor();
  assert.equal(await page.locator('[data-session-state="started"]').count(), 0);
  await refresh();
  await page.locator('[data-loop-readiness="held"]').waitFor();
  assert.equal(await at("roster-start").isDisabled(), true);
  assert.equal(await at("roster-undelivered-submit").isEnabled(), true);
  await control("/loop/released");
  await refresh();

  // Keyboard use, and a start whose answer is lost.
  const sessions = at("session-id");
  await sessions.first().click();
  await page.keyboard.press("ArrowDown");
  assert.equal(await sessions.nth(1).getAttribute("aria-selected"), "true");
  assert.equal(
    await sessions.nth(1).evaluate((node) => node === document.activeElement),
    true,
  );
  const startSeen = await loseNextReply("**/sessions/*/start");
  await start(1);
  // The one in the chair is checked again before it is repeated.
  await at("roster-confirm").check();
  await page.getByRole("button", { name: "Retry start (same key)" }).click();
  await says("Started SHIFT-1");
  await startSeen();
  for (const n of [2, 3, 6]) {
    await start(n);
    await says(`Started SHIFT-${n}`);
  }

  const scanFor = async (n) => {
    await choose(n);
    await at("roster-open-scan").click();
    await page.getByRole("heading", { name: `Scan for SHIFT-${n}` }).waitFor();
    await at("scan-recipe-select").locator("option").first().waitFor({ state: "attached" });
  };
  const scanSerial = async (serial) => {
    await at("scan-serial-input").fill(serial);
    await page.keyboard.press("Enter");
    await page.locator(`[data-scan-serial-view="${serial}"]`).waitFor();
  };
  const addLot = async (code, quantity, insteadOf) => {
    await at("scan-lot-input").fill(code);
    await page.keyboard.press("Enter");
    await at("scan-component-qty").fill(quantity);
    if (insteadOf) {
      await at("scan-substituted-for").selectOption({ label: insteadOf });
      await at("scan-substitution-reason").fill("out_of_stock");
    }
    await at("scan-add-component").click();
    await page.getByRole("button", { name: new RegExp(`lot ${code}$`) }).waitFor();
  };
  const kit = async () => {
    await addLot("LOT-TUBING", "1");
    await addLot("LOT-SALINE", "0.5");
  };
  const back = async () => {
    await page.getByRole("button", { name: "Back to roster" }).click();
    await at("roster-outcome-section").waitFor();
  };
  const finish = async (n, outcome, reason) => {
    if (outcome) await at("roster-outcome-select").selectOption(outcome);
    if (reason) await at("roster-finish-reason").fill(reason);
    await at("roster-end-session").click();
    await says(`Recorded ${outcome ?? "completed"} for SHIFT-${n}`);
  };

  // A lost answer is found again by its receipt.
  await scanFor(1);
  await scanSerial("SYN-DZ-1");
  assert.equal(
    await at("scan-lot-input").evaluate((node) => node === document.activeElement),
    true,
  );
  await kit();
  const useSeen = await loseNextReply("**/sessions/*/uses");
  await at("scan-submit").click();
  await at("scan-check-receipt").click();
  await at("recorded-use-id").waitFor();
  assert.equal(await at("scan-submit").isDisabled(), true);
  await readable();
  await useSeen();
  await page.screenshot({ path: "/browser/shift-scan.png", fullPage: true });
  await back();
  await finish(1);

  // Another patient's used dialyzer is stopped on the screen. That the server refuses
  // it as well is checked in tests/components/journey. Then saline is replaced.
  await scanFor(2);
  await scanSerial("SYN-DZ-1");
  await addLot("LOT-TUBING", "1");
  await page.getByText("It needs its test after the cleaning.").waitFor();
  assert.equal(await at("scan-submit").isDisabled(), true);
  await scanSerial("SYN-DZ-2");
  await addLot("LOT-SALINE-ALT", "0.5", "SALINE");
  await at("scan-submit").click();
  await at("recorded-use-id").waitFor();
  await back();
  await finish(2, "shortened", "power_failure");

  // The patient's own dialyzer needs all three checks.
  await scanFor(3);
  await scanSerial("SYN-OWN-3");
  await kit();
  await at("scan-submit").click();
  await at("scan-error").waitFor();
  for (const check of ["serial-matches", "model-matches", "not-expired"])
    await at(`byo-${check}`).check();
  await at("scan-submit").click();
  await at("recorded-use-id").waitFor();
  await back();
  await finish(3);

  // A damaged label is typed by hand and says so.
  await scanFor(6);
  await scanSerial("SYN-DZ-4");
  await at("scan-capture-mode").selectOption("manual");
  await at("scan-capture-reason").fill("label_damaged");
  await kit();
  await at("scan-submit").click();
  await at("recorded-use-id").waitFor();
  await back();
  await finish(6);

  await choose(4);
  await at("roster-opened-code").fill("SYN-DZ-3");
  await at("roster-opened-add").click();
  await page.getByRole("button", { name: /Remove DZ · SYN-DZ-3/ }).waitFor();
  await at("roster-undelivered-reason").fill("patient_declined");
  await at("roster-undelivered-submit").click();
  await says("Recorded cancelled for SHIFT-4");
  await choose(5);
  await at("roster-undelivered-select").selectOption("missed");
  await at("roster-undelivered-reason").fill("patient_absent");
  await at("roster-undelivered-submit").click();
  await says("Recorded missed for SHIFT-5");

  await refresh();
  for (const [state, count] of Object.entries({
    draft: 0, started: 0, completed: 3, shortened: 1, cancelled: 1, missed: 1,
  }))
    assert.equal(
      await page.locator(`[data-count-${state}]`).getAttribute(`data-count-${state}`),
      String(count),
    );
  await page.screenshot({ path: "/browser/shift-roster.png", fullPage: true });

  // The other operator has the same identifiers and sees none of this.
  const other = await open("blair");
  await other.getByRole("button", { name: /Site / }).first().click();
  await other.getByRole("button", { name: "Roster", exact: true }).click();
  const empty = other.waitForResponse((r) => r.url().includes(`service_date=${day}`));
  await other.locator("[data-roster-refresh]").click();
  assert.deepEqual((await (await empty).json()).sessions, []);
  await other.getByText("No sessions loaded for this service date.").waitFor();

  console.log(await control("/verify"));

  // A nurse has no way to billing, on the screen or past it.
  assert.equal(await page.getByRole("button", { name: "Billing", exact: true }).count(), 0);
  const status = (view, path) =>
    view.evaluate(async (url) => (await fetch(url)).status, `/api/v1/billing/${path}`);
  assert.equal(await status(page, "reviews"), 403);

  // The billing person of the first operator. The page shows where a bill is wrong.
  await other.getByRole("button", { name: "Change site" }).click();
  const chosen = other.waitForResponse((r) => r.url().endsWith("/api/v1/me/context"));
  await other.getByRole("button", { name: /Operator 0+-0+-0+-0+-0+1 / }).click();
  const { csrf } = await (await chosen).json();
  await other.getByRole("button", { name: "Billing", exact: true }).click();
  const bill = (name, value) =>
    other.locator(value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`);
  await other.getByText("Nothing matches this choice.").waitFor();

  // Comparing the day loses its answer. The same request is sent once more.
  const keys = [];
  await other.route("**/billing/comparisons", async (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    if (keys.length > 1) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await bill("billing-date").fill(day);
  await bill("billing-compare").click();
  await other.getByRole("button", { name: "Try again (same request)" }).click();
  await other.getByText(`Compared the bookings of ${day}.`).waitFor();
  assert.equal(new Set(keys).size, 1);
  assert.equal(keys.length, 2);
  await bill("billing-count", "pending/4").waitFor();

  // The invoices arrive from the billing system, not from a screen.
  const invoices = async (lines) => {
    const answer = await other.evaluate(
      async ([token, body]) => {
        const response = await fetch("/api/v1/billing/invoices", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-csrf-token": token,
            "idempotency-key": crypto.randomUUID(),
          },
          body: JSON.stringify(body),
        });
        return [response.status, await response.text()];
      },
      [csrf, { occurred_at: new Date().toISOString(), lines }],
    );
    assert.equal(answer[0], 201, answer[1]);
  };
  const line = (n, amount, revision = 1) => ({
    source: "ledger", line_ref: `INV-${n}`, revision, source_booking_id: `SHIFT-${n}`,
    service_date: day, code: "HD-FIRST", amount_minor: amount, currency: "INR",
    ownership: "FIRST",
  });
  await invoices([line(1, 250000), line(2, 260000), line(3, 250000), line(4, 250000)]);
  await bill("billing-refresh").click();
  await bill("billing-count", "mismatch/3").waitFor();
  const second = other.getByRole("button", { name: /SHIFT-2/ });
  await second.focus();
  await other.keyboard.press("Enter");
  await bill("review-state", "mismatch").waitFor();
  assert.match(await bill("billing-difference").innerText(), /100\.00 INR/);
  assert.equal(await second.evaluate((node) => node === document.activeElement), true);

  // The corrected line is compared again at once. Both revisions stay readable.
  await other.getByRole("button", { name: "Invoices", exact: true }).click();
  const columns =
    "source,line_ref,revision,source_booking_id,service_date,code,amount,currency,ownership";
  await bill("field-invoices").setInputFiles({
    name: "invoices.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      `${columns}\nledger,INV-2,2,SHIFT-2,${day},HD-FIRST,2500.00,INR,FIRST\n`,
    ),
  });
  await bill("send-file", "true").click();
  await bill("compared", "SHIFT-2/matched").waitFor();
  await other.getByRole("button", { name: "Billing", exact: true }).click();
  // Bookings that agree need no attention, so they are only shown when asked for.
  await bill("billing-count", "mismatch/2").waitFor();
  assert.equal(await second.count(), 0);
  await bill("billing-filter").selectOption("matched");
  await second.click();
  await bill("review-state", "matched").waitFor();
  await bill("invoice-line", "ledger/INV-2/1/replaced").waitFor();
  await bill("invoice-line", "ledger/INV-2/2/current").waitFor();
  assert.equal(await bill("billing-difference").count(), 0);
  await readable(other);
  await other.screenshot({ path: "/browser/shift-billing.png", fullPage: true });

  // The direct link shows nothing to a nurse, or to the other operator.
  const link = `reviews/${await other.evaluate(
    async () => (await (await fetch("/api/v1/billing/reviews?state=matched")).json()).reviews[0].session_id,
  )}`;
  assert.equal(await status(other, link), 200);
  assert.equal(await status(page, link), 403);
  await other.getByRole("button", { name: "Change site" }).click();
  await other.getByRole("button", { name: /Operator 0+-0+-0+-0+-0+2 / }).click();
  await other.getByRole("button", { name: "Roster", exact: true }).waitFor();
  assert.equal(await other.getByRole("button", { name: "Billing", exact: true }).count(), 0);
  assert.equal(await status(other, link), 403);
  assert.equal(await bill("billing-drawer").count(), 0);
  console.log(await control("/verify-billing"));

  // The centre looks again by itself. A hold appears without a click.
  await page.getByRole("button", { name: "Centre", exact: true }).click();
  const starting = (state) => page.locator(`[data-start="${state}"]`).waitFor();
  await starting("allowed");
  await control("/loop/held");
  await at("hold").waitFor();
  await starting("blocked");
  await control("/loop/released");
  await starting("allowed");
  assert.equal(await at("hold").count(), 0);

  // Without the network, nothing on the page counts as known.
  await page.context().setOffline(true);
  await at("centre-unknown").waitFor();
  await starting("blocked");
  await page.context().setOffline(false);
  await starting("allowed");
  assert.equal(await at("centre-unknown").count(), 0);

  // A reading above the limit loses its answer. It holds the loop once.
  await at("field-meter").fill(meter);
  await at("field-value").fill("60");
  await at("field-unit").fill("ppm");
  const readingSeen = await loseNextReply("**/api/v1/readings");
  await at("save-reading").click();
  await at("unanswered").waitFor();
  assert.equal(await at("saved").count(), 0);
  await at("retry").click();
  await says("it put the loop on hold");
  await readingSeen();
  await at("hold").waitFor();
  await starting("blocked");

  // Everything that is missing needs an owner before the handover. By keyboard.
  await at("field-present").fill("2");
  await at("field-needed").fill("2");
  await page.keyboard.press("Tab");
  await page.locator('[data-gap="release_blocked/unowned"]').waitFor();
  // A new stop makes the page look once more, and until then it saves nothing.
  await says("Start blocked: On hold");
  await at("save-shift").focus();
  await page.keyboard.press("Enter");
  await says("needs an owner and a due time");
  const gaps = await at("owner-me").evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("data-owner-me")).filter((name) => name !== "fault"),
  );
  assert.ok(gaps.includes("release_blocked"));
  assert.ok(!gaps.includes("staff_unknown"));
  for (const gap of gaps) {
    await page.locator(`[data-owner-me="${gap}"]`).click();
    await at(`field-due-${gap}`).fill(`${Number(day.slice(0, 4)) + 1}-01-01T08:00`);
  }
  await at("save-shift").focus();
  await page.keyboard.press("Enter");
  await says("Handover 1 is saved.");
  assert.equal(await page.locator('[data-gap$="/unowned"]').count(), 0);
  assert.equal(await at("task").count(), gaps.length);
  await readable();
  await page.screenshot({ path: "/browser/shift-centre.png", fullPage: true });
  console.log("Worked one shift in the browser and matched the hand-worked totals.");
});
