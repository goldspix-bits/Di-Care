// Give a newcomer access with the real second factor, then end it. The server reads
// access from the database here. The rows are checked in tests/components/people-ui.
import assert from "node:assert/strict";
import { control, oneTimeCode, open, run } from "./browser-open.mjs";

await run(async () => {
  const { entity, newcomer } = JSON.parse(await control("/people/prepare"));
  const place = (page) => page.getByRole("button", { name: new RegExp(`Entity ${entity}`) });
  // Before the approval, the newcomer cannot even choose a place.
  await assert.rejects(open("blair", 4000));

  const page = await open("avery");
  await place(page).click();
  const at = (field, value) =>
    page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
  // Whoever gives access sees nothing of the care, the stock or the money.
  await page.getByRole("button", { name: "People", exact: true }).waitFor();
  for (const name of ["Roster", "Stock", "Billing", "Audit"])
    assert.equal(await page.getByRole("button", { name, exact: true }).count(), 0);
  await page.getByRole("button", { name: "People", exact: true }).click();
  await at("request", newcomer).waitFor();

  // What Avery asks for has to be approved by somebody else.
  await at("field-name").fill("Casey Demo");
  await at("field-account").fill("casey-1");
  await at("field-role").selectOption("warehouse");
  const until = new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10);
  await at("field-until").fill(until);
  await at("field-reason").fill("New in the store");
  await at("ask").click();
  await at("saved", "ask").waitFor();
  await at("request", "casey-1").getByText("Another administrator has to decide.").waitFor();
  assert.equal(await at("approve", "casey-1").count(), 0);

  await at("field-decision-reason").fill("Contract seen");
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    at("approve", newcomer).click(),
  ]);
  await popup.waitForURL("http://oidc:8080/**");
  const code = popup.locator("#otp");
  const password = popup.locator("#password");
  await code.or(password).first().waitFor();
  if (await password.count()) {
    if (await popup.locator("#username").isVisible())
      await popup.locator("#username").fill("avery.demo");
    await password.fill("demo-login-avery");
    await popup.locator("#kc-login").click();
    await code.waitFor();
  }
  await code.fill(oneTimeCode(Math.floor(Date.now() / 30000)));
  await popup.locator("#kc-login").click();
  await at("saved", "requests").waitFor();
  await at("grant", `${newcomer}/capture/active`).waitFor();
  await page.screenshot({ path: "/browser/people.png", fullPage: true });

  // No restart was needed. The newcomer works in this role and in no other.
  const nurse = await open("blair");
  await place(nurse).click();
  await nurse.getByRole("button", { name: "Stock", exact: true }).waitFor();
  assert.equal(await nurse.getByRole("button", { name: "People", exact: true }).count(), 0);
  const read = (path) =>
    nurse.evaluate(async (path) => (await fetch(`/api/v1/${path}`)).status, path);
  assert.deepEqual([await read("kits"), await read("people")], [200, 403]);

  // The end counts on the very next request.
  await at("choose-end", newcomer).click();
  await at("field-end-reason").fill("Left the centre");
  await at("end", newcomer).click();
  await at("saved", "grants").waitFor();
  assert.equal(await read("kits"), 403);
  await control("/people/verify");
  console.log("Gave a newcomer access with two people and a second factor, and ended it.");
});
