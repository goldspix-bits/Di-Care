// Send labelled units from a depot to a ward. One arrives, and the other is found on the
// shelf. The rows are checked in tests/components/moves-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { depot, ward } = JSON.parse(await control("/moves/prepare"));
  const enter = async (name, entity) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    const choose = async (field, text) => {
      const option = at(`field-${field}`).locator("option", { hasText: text });
      await at(`field-${field}`).selectOption(await option.getAttribute("value"));
    };
    const tab = (label) => page.getByRole("button", { name: label, exact: true }).click();
    return { page, at, choose, tab };
  };

  const store = await enter("avery", depot);
  await store.tab("Deliveries");
  await store.at("field-item-code").fill("DZ-MOVE");
  await store.at("field-item-base").fill("each");
  await store.at("save-item").click();
  await store.at("saved", "item").waitFor();
  await store.at("field-source").fill("Supplier A");
  await store.at("field-reference").fill("DN-MOVE");
  await store.at("field-unit").selectOption({ label: "DZ-MOVE, each" });
  await store.at("field-quantity").fill("3");
  await store.at("field-lot").fill("LOT-MOVE");
  await store.at("field-expiry").fill("2099-01-31");
  await store.at("field-labels").fill("move-1 move-2 move-3");
  await store.at("add-line").click();
  await store.at("line", "1").waitFor();
  await store.at("save-delivery").click();
  await store.at("saved", "delivery").waitFor();

  await store.tab("Stock moves");
  await store.choose("send-lot", "LOT-MOVE");
  await store.choose("send-to", "ward");
  // Labelled units never go as a bare quantity, and what was typed stays.
  await store.at("field-send-quantity").fill("2");
  await store.at("send", "true").click();
  await store.page.getByText("These units have labels.").waitFor();
  await store.at("field-send-quantity").fill("");
  await store.at("field-send-labels").fill("move-1 move-2");
  await store.at("send", "true").click();
  await store.at("saved", "send").waitFor();
  await store.at("shipment", "sent/LOT-MOVE").getByText("Not received yet.").waitFor();

  // Only one of them is in the parcel. The server saves that, but its answer is lost.
  const nurse = await enter("blair", ward);
  await nurse.tab("Stock moves");
  await nurse.at("shipment", "incoming/LOT-MOVE").waitFor();
  let sent = 0;
  await nurse.page.route("**/api/v1/shipments/*/arrival", async (route) => {
    if (sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await nurse.at("field-amount-LOT-MOVE").fill("move-1");
  await nurse.at("receive-part", "LOT-MOVE").click();
  await nurse.at("unanswered", "board").waitFor();
  await nurse.at("retry", "board").click();
  await nurse.at("saved", "board").waitFor();
  await nurse.page.getByText("The sender has to settle what is missing.").waitFor();
  await nurse.page.screenshot({ path: "/browser/moves.png", fullPage: true });

  // The ward stops its new lot for a moment. A held lot is not usable.
  await nurse.choose("block-lot", "LOT-MOVE");
  await nurse.at("field-block-reason").fill("Recall notice");
  await nurse.at("hold", "true").click();
  await nurse.at("held", "LOT-MOVE").waitFor();
  await nurse.at("lift", "LOT-MOVE").click();
  await nurse.page.getByText("Nothing is set aside.").waitFor();

  await store.at("look", "true").click();
  const rest = store.at("shipment", "sent/LOT-MOVE");
  await rest.getByText("1 of 2 arrived.").waitFor();
  await store.at("field-amount-LOT-MOVE").fill("move-2");
  await store.at("field-outcome-LOT-MOVE").selectOption("back");
  await store.at("field-reason-LOT-MOVE").fill("Still on the shelf");
  await store.at("settle", "LOT-MOVE").click();
  await store.page.getByText("Nothing is on its way.").waitFor();

  await control("/moves/verify");
  console.log("Sent two labelled units, received one of them once, and put the other back.");
});
