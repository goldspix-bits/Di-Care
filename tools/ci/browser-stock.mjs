// Count a lot, ask for its correction and let somebody else approve it with the
// real second factor. The rows are checked in tests/components/variance-ui.
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { control, open, run } from "./browser-open.mjs";

const oneTimeCode = (step) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", "synthetic-otp-avery").update(counter).digest();
  const number = digest.readUInt32BE(digest[19] & 15) & 0x7fffffff;
  return String(number % 1000000).padStart(6, "0");
};

await run(async () => {
  const { entity, lot } = JSON.parse(await control("/stock/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    await page.getByRole("button", { name: new RegExp(`Entity ${entity}`) }).click();
    await page.getByRole("button", { name: "Stock", exact: true }).click();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    return { page, at };
  };

  const nurse = await enter("blair");
  await nurse.at("case-count", "0/0").waitFor();
  await nurse.at("field-lot-code").fill(lot);
  await nurse.at("field-lot-code").press("Enter");
  await nurse.at("field-observed").fill("128");
  await nurse.at("field-cost").fill("600");
  // The server saves the count, but its answer is lost.
  let sent = 0;
  await nurse.page.route("**/api/v1/counts", async (route) => {
    if (route.request().method() !== "POST" || sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await nurse.at("save-count").click();
  await nurse.at("unanswered", "count").waitFor();
  await nurse.at("retry", "count").click();
  await nurse.at("saved", "count").waitFor();
  await nurse.at("case-count", "1/1").waitFor();
  await nurse.at("evidence").getByText("counted 128, difference -12 box").waitFor();
  await nurse.at("field-request-cause").fill("Box damaged");
  await nurse.at("field-request-evidence").fill("photo/1");
  await nurse.at("ask", "correction").click();
  await nurse.at("saved", "case").waitFor();
  assert.equal(await nurse.at("decide").count(), 0);

  const checker = await enter("avery");
  assert.equal(await checker.at("find-lot").count(), 0);
  await checker.at("case").click();
  await checker.at("adjustment", "1/open").waitFor();
  await checker.at("field-decision-reason").fill("Photo checked");
  const approve = async () => {
    const [popup] = await Promise.all([
      checker.page.waitForEvent("popup"),
      checker.at("decide", "approve").click(),
    ]);
    return popup;
  };

  // A window that is closed without the code sends nothing.
  const closed = await approve();
  await closed.waitForURL("http://oidc:8080/**");
  await closed.close();
  await checker.at("refused", "case").waitFor();
  await checker.at("adjustment", "1/open").waitFor();

  const popup = await approve();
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
  await checker.at("saved", "case").waitFor();
  await checker.at("adjustment", "1/posted").waitFor();
  await checker.at("case-count", "0/0").waitFor();
  await checker.page.screenshot({ path: "/browser/stock.png", fullPage: true });

  // The nurse's page and a direct link show the same end. Another site shows none.
  await nurse.at("refresh").click();
  await nurse.at("case-count", "0/0").waitFor();
  const link = await checker.page.evaluate(async () => {
    const { adjustments } = await (await fetch("/api/v1/stock-adjustments")).json();
    return adjustments.length;
  });
  assert.equal(link, 0);
  await nurse.page.getByRole("button", { name: "Change site" }).click();
  assert.equal(await nurse.at("evidence").count(), 0);
  await nurse.page.getByRole("button", { name: /Operator 0+-0+-0+-0+-0+2 / }).click();
  await nurse.page.getByRole("button", { name: "Stock", exact: true }).click();
  await nurse.at("case-count", "0/0").waitFor();

  await control("/stock/verify");
  console.log("Corrected one count with an independent decision and a real second factor.");
});
