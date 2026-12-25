// Type the totals of a month as a manager, then open every page of the head office. A
// nurse can open none. The figures themselves are checked in tests/components/network.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { places } = JSON.parse(await control("/network/prepare"));
  const enter = async (name, place = places[0]) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${place}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    return page;
  };
  const statuses = (page, ...paths) =>
    page.evaluate(
      async (asked) =>
        Promise.all(asked.map(async (path) => (await fetch(`/api/v1/${path}`)).status)),
      paths,
    );
  const nurse = await enter("avery");
  assert.equal(await nurse.getByRole("button", { name: "All centres" }).count(), 0);
  assert.deepEqual(
    await statuses(nurse, "network", "network/care", "network/money", "network/supply", "network/lots?lot_code=L1", "monthly-totals"),
    [403, 403, 403, 403, 403, 403],
  );

  const manager = await enter("avery", places[1]);
  assert.equal(await manager.getByRole("button", { name: "CEO view" }).count(), 0);
  await manager.getByRole("button", { name: "Monthly totals", exact: true }).click();
  const type = (field, value) => manager.locator(`[data-field-${field}]`).fill(value);
  await type("patients", "40");
  await type("catheter_patients", "41");
  await manager.locator("[data-save]").click();
  await manager.getByText("can't be more than").waitFor();
  await type("catheter_patients", "2");
  await type("infections", "1");
  await type("catheter_days", "400");
  await manager.locator("[data-save]").click();
  await manager.getByText("The head office can see it now.").waitFor();
  await manager.getByText("version 1.").waitFor();
  await manager.screenshot({ path: "/browser/monthly.png", fullPage: true });
  assert.deepEqual(await statuses(manager, "network", "network/care"), [403, 403]);

  const page = await enter("blair");
  const work = page.getByRole("navigation", { name: "Work" }).getByRole("button");
  assert.deepEqual(await work.allInnerTexts(), [
    "CEO view",
    "All centres",
    "One centre",
    "Finance",
    "Patients and journey",
    "Clinical and workforce",
    "Stock and machines",
    "Strategy and gaps",
    "KPI library",
    "Benchmarks",
  ]);
  const tab = (name) => page.getByRole("button", { name, exact: true }).click();
  await tab("All centres");
  await page.getByText("No centre has a booking in the last full week.").waitFor();
  await page.getByText("Nothing waits for anybody.").waitFor();
  const seen = await page.evaluate(async () => (await fetch("/api/v1/network")).json());
  assert.deepEqual(seen.centres.map((one) => one.entity_id).sort(), places);
  // The typed totals arrive, and stay apart from the counted figures.
  await tab("Clinical and workforce");
  const typed = page.getByRole("region", { name: "Typed totals" });
  await typed.locator('[data-measure="infections"]').getByText("2.5").first().waitFor();
  await typed.locator('[data-measure="catheters"]').getByText("5%").first().waitFor();
  await page.getByText("A clinician still has to approve").waitFor();
  await tab("Patients and journey");
  await page.getByText("From the booking to the next step").waitFor();
  await tab("One centre");
  await page.locator("[data-field-centre]").selectOption({ index: 1 });
  await page.getByRole("heading", { name: /^What waits: / }).waitFor();
  await tab("Finance");
  await page.getByText("No care with an agreed rate is recorded").waitFor();
  await page.getByText("No invoice is late.").waitFor();
  await tab("Stock and machines");
  await page.getByText("No centre has kits, bookings and deliveries").waitFor();
  await page.locator("[data-field-lot]").fill("NO-SUCH-LOT");
  await page.locator("[data-find-lot]").click();
  await page.getByText("No centre has a lot NO-SUCH-LOT.").waitFor();
  await tab("Strategy and gaps");
  await page.locator('[data-gap="prescribed"]').waitFor();
  await tab("KPI library");
  await page.locator('[data-kpi="infections"] summary').click();
  await page.getByText("Infections from a catheter ÷ catheter days × 1,000").waitFor();
  await tab("Benchmarks");
  await page.locator('[data-reference="catheters"]').getByText("Reached by all 1").waitFor();
  await tab("CEO view");
  await page.locator('[data-signal="infections"]').getByText("2.5").waitFor();
  await page.screenshot({ path: "/browser/ceo.png", fullPage: true });
  await page.locator('[data-signal="infections"]').getByRole("button").click();
  await page.getByRole("heading", { name: "Clinical and workforce" }).waitFor();
  await tab("All centres");
  // Sums are all that this role can read.
  assert.deepEqual(
    await statuses(page, "network", "network/care", "network/money", "network/supply", "network/lots?lot_code=L1", "monthly-totals", "rosters?service_date=2026-01-01", "follow-ups", "digests", "audit"),
    [200, 200, 200, 200, 200, 403, 403, 403, 403, 403],
  );
  await page.screenshot({ path: "/browser/network.png", fullPage: true });
  console.log("Typed a month as a manager, and read it as the head office.");
  console.log("Compared two places as the head office, which can open nothing else.");
});
