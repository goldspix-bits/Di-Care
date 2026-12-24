// Add an item, then receive a labelled delivery whose answer is lost. The rows are
// checked in tests/components/receiving-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { entity } = JSON.parse(await control("/receiving/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    return page;
  };
  const page = await enter("avery");
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  assert.equal(await page.getByRole("button", { name: "Roster", exact: true }).count(), 0);
  await page.getByRole("button", { name: "Deliveries", exact: true }).click();

  await at("field-item-code").fill("DIALYZER");
  await at("field-item-base").fill("each");
  await at("field-item-pack").fill("carton");
  await at("field-item-factor").fill("12");
  await at("save-item").click();
  await at("saved", "item").waitFor();

  await at("field-source").fill("Supplier A");
  await at("field-reference").fill("DN-1");
  const line = async (unit, quantity, lot, labels) => {
    await at("field-unit").selectOption({ label: unit });
    await at("field-quantity").fill(quantity);
    await at("field-lot").fill(lot);
    await at("field-expiry").fill("2099-01-31");
    await at("field-labels").fill(labels);
    await at("add-line").click();
  };
  await line("DIALYZER, each", "2", "LOT-A", "new-1 new-2");
  await at("line", "1").waitFor();
  await line("DIALYZER, carton of 12 each", "2", "LOT-B", "");
  await at("line", "2").waitFor();
  // The server saves the delivery, but its answer is lost.
  let sent = 0;
  await page.route("**/api/v1/goods-receipts", async (route) => {
    if (route.request().method() !== "POST" || sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await at("save-delivery").click();
  await at("unanswered", "delivery").waitFor();
  await at("retry", "delivery").click();
  await at("saved", "delivery").waitFor();
  await at("receipt", "DN-1").getByText("2 carton DIALYZER (24 each), lot LOT-B").waitFor();
  await page.screenshot({ path: "/browser/deliveries.png", fullPage: true });

  // The same note is refused, and what was typed stays.
  await at("field-source").fill("Supplier A");
  await at("field-reference").fill("DN-1");
  await line("DIALYZER, each", "1", "LOT-A", "");
  await at("save-delivery").click();
  await page.getByText("This delivery note was entered before.").waitFor();
  await at("line", "1").waitFor();

  // Chairside staff find the unit and have no way to receive or label one.
  const nurse = await enter("blair");
  assert.equal(await nurse.getByRole("button", { name: "Deliveries", exact: true }).count(), 0);
  const seen = await nurse.evaluate(async () => {
    const read = async (path) => (await fetch(`/api/v1/${path}`)).status;
    return [await read("serials/NEW-1"), await read("goods-receipts")];
  });
  assert.deepEqual(seen, [200, 403]);

  await control("/receiving/verify");
  console.log("Received one labelled delivery once, although its answer was lost.");
});
