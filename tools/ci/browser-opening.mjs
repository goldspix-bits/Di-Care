// Count the first stock, have it returned once and signed with the real second factor,
// then put it into stock. The rows are checked in tests/components/opening-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";
import { confirmAsAvery } from "./browser-factor.mjs";

await run(async () => {
  const { entity } = JSON.parse(await control("/opening/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("heading", { name: "Your workspace" }).waitFor();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    await page.getByRole("button", { name: "Opening stock", exact: true }).click();
    return { page, at };
  };
  const stores = await enter("blair");
  const count = async (quantity, labels) => {
    await stores.at("field-unit").selectOption({ label: "DZ-FIRST, each" });
    await stores.at("field-quantity").fill(quantity);
    await stores.at("field-lot").fill("LOT-FIRST");
    await stores.at("field-expiry").fill("2099-01-31");
    await stores.at("field-labels").fill(labels);
    await stores.at("add-line").click();
    await stores.at("line", "1").waitFor();
    await stores.at("save-count").click();
    await stores.at("saved", "opening").waitFor();
  };
  await count("3", "");
  assert.equal(await stores.at("sign").count(), 0);

  const lead = await enter("avery");
  // The lead signs and neither counts nor posts.
  assert.equal(await lead.at("save-count").count(), 0);
  const decide = async (verdict, reason) => {
    await lead.at("look").click();
    await lead.at("count", "open").waitFor();
    await lead.at("field-answer").fill(reason);
    const [popup] = await Promise.all([
      lead.page.waitForEvent("popup"),
      lead.at(verdict).click(),
    ]);
    await confirmAsAvery(popup);
    await lead.at("saved", "counts").waitFor();
  };
  await decide("return", "Labels are missing");
  await stores.at("look").click();
  await stores.at("count", "returned").getByText("labels are missing").waitFor();
  assert.equal(await stores.at("post").count(), 0);

  await count("2", "first-1 first-2");
  await decide("sign", "Counted together");
  await lead.page.screenshot({ path: "/browser/opening.png", fullPage: true });
  assert.equal(await lead.at("post").count(), 0);
  await stores.at("look").click();
  await stores.at("post").click();
  await stores.at("count", "in_stock").waitFor();

  // One label is damaged, and one unit goes back to its supplier.
  await stores.page.getByRole("button", { name: "Labels and returns", exact: true }).click();
  await stores.at("field-label-serial").fill("first-1");
  await stores.at("find-label").click();
  await stores.at("label-found", "FIRST-1").waitFor();
  await stores.at("field-label-reason").fill("Torn");
  await stores.at("reprint").click();
  await stores.at("print-label", "FIRST-1").waitFor();
  await stores.page.screenshot({ path: "/browser/label.png", fullPage: true });
  // On paper there is the label and nothing else.
  await stores.page.emulateMedia({ media: "print" });
  assert.equal(await stores.at("reprint").count(), 0);
  assert.equal(await stores.at("print-label", "FIRST-1").isVisible(), true);
  assert.equal(await stores.at("save-return").isVisible(), false);
  await stores.page.emulateMedia({ media: "screen" });

  await stores.at("field-return-supplier").fill("Maker");
  await stores.at("field-return-note").fill("RMA-1");
  await stores.at("field-return-lot").selectOption({ index: 1 });
  await stores.at("field-return-labels").fill("first-2");
  await stores.at("field-return-reason").fill("Recalled");
  await stores.at("save-return").click();
  await stores.at("returned", "RMA-1").getByText("FIRST-2").waitFor();

  await control("/opening/verify");
  console.log("Put a counted and signed first stock on the books once, printed one label again and sent one unit back.");
});
