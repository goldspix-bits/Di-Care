// Read as one person, then look up those reads as an auditor. The rows are checked
// in tests/components/audit-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { entity, person } = JSON.parse(await control("/audit/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    return page;
  };
  const nurse = await enter("avery");
  assert.equal(await nurse.getByRole("button", { name: "Audit", exact: true }).count(), 0);
  const read = await nurse.evaluate(async () => {
    const status = async (path) => (await fetch(`/api/v1/${path}`)).status;
    return [await status("serials/NOBODY-1"), await status("kits"), await status("audit")];
  });
  assert.deepEqual(read, [404, 200, 403]);

  const page = await enter("blair");
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  assert.equal(await page.getByRole("button", { name: "Stock", exact: true }).count(), 0);
  await page.getByRole("button", { name: "Audit", exact: true }).click();
  await at("row", "readKits/allowed").first().waitFor();
  await at("field-person").fill(person);
  await at("field-record").fill("nobody-1");
  await at("refused-only").click();
  await at("search", "true").click();
  await page.getByRole("heading", { name: /^1 from / }).waitFor();
  await page.getByText("Record NOBODY-1").waitFor();
  await page.screenshot({ path: "/browser/audit.png", fullPage: true });
  await control("/audit/verify");
  console.log("Looked up one refused read by person and record, as an auditor.");
});
