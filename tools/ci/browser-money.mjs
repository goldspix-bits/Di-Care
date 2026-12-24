// Billing asks for a rate and enters a bill with its photo. Somebody else approves both
// with a second factor. The rows are checked in tests/components/money-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";
import { confirmAsAvery } from "./browser-factor.mjs";

await run(async () => {
  const { entity } = JSON.parse(await control("/money/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    const tab = (label) => page.getByRole("button", { name: label, exact: true }).click();
    return { page, at, tab };
  };

  const clerk = await enter("blair");
  await clerk.tab("Rates");
  await clerk.at("unpriced", "HD-FIRST").waitFor();
  await clerk.at("field-target").selectOption("new");
  for (const [field, value] of [
    ["payer", "PAYER"], ["contract", "SYN-26"], ["package", "HD"], ["service", "HD-FIRST"],
    ["amount", "3,000.50"], ["from", "2026-01-01"], ["source", "contract/26/p4"],
  ])
    await clerk.at(`field-${field}`).fill(value);
  await clerk.at("ask", "true").click();
  await clerk.at("saved", "ask").waitFor();
  assert.equal(await clerk.at("approve").count(), 0);

  const boss = await enter("avery");
  const confirm = async (button) => {
    const [popup] = await Promise.all([boss.page.waitForEvent("popup"), button.click()]);
    await confirmAsAvery(popup);
  };
  await boss.tab("Rates");
  await boss.at("change", "HD-FIRST").getByText("₹3,000.50").waitFor();
  await boss.at("field-why").fill("Same as the contract");
  await confirm(boss.at("approve", "HD-FIRST"));
  await boss.at("rate", "HD-FIRST/300050").waitFor();
  assert.equal(await boss.at("unpriced", "HD-FIRST").count(), 0);
  await boss.page.screenshot({ path: "/browser/rates.png", fullPage: true });

  // The answer to the bill is lost once. It is still entered once.
  await clerk.tab("Expenses");
  await clerk.at("field-photo").setInputFiles({
    name: "bill.png", mimeType: "image/png", buffer: await clerk.page.screenshot(),
  });
  await clerk.at("bill").waitFor();
  for (const [field, value] of [
    ["source", "REC-UI-1"], ["supplier", "Synthetic Service Co"],
    ["billed_on", "2026-12-01"], ["amount", "1250"], ["asset", "RO-2"],
  ])
    await clerk.at(`field-${field}`).fill(value);
  let sent = 0;
  await clerk.page.route("**/api/v1/expenses", async (route) => {
    if (route.request().method() !== "POST" || sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await clerk.at("enter", "true").click();
  await clerk.at("unanswered", "enter").waitFor();
  await clerk.at("retry", "enter").click();
  await clerk.at("expense", "REC-UI-1/open").waitFor();

  await boss.tab("Expenses");
  await boss.at("expense", "REC-UI-1/open").getByText("Synthetic Service Co").waitFor();
  await boss.at("show").click();
  const picture = boss.at("bill");
  await picture.waitFor();
  assert.ok(await picture.evaluate((image) => image.decode().then(() => image.naturalWidth)));
  await boss.page.screenshot({ path: "/browser/expenses.png", fullPage: true });
  await boss.at("field-why").fill("Work was done");
  await confirm(boss.at("approve", "REC-UI-1"));
  await boss.at("expense", "REC-UI-1/approved").waitFor();

  await control("/money/verify");
  console.log("Approved one rate and one photographed bill with a second person and factor.");
});
