// A practice shift on an installation, in a browser, with made-up people only:
//   node mock-shift.mjs people|stock|shift|look|weekly STATE_FILE
// The state file names the installation and its accounts. It is written again, because
// each person chooses a new password at the first sign-in.
import assert from "node:assert/strict";
import { createHmac, randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { chromium } from "../../web/node_modules/playwright/index.mjs";

const [part, file] = process.argv.slice(2);
const state = JSON.parse(readFileSync(file, "utf8"));
const keep = () => writeFileSync(file, JSON.stringify(state, null, 2));
const browser = await chromium.launch({
  headless: true,
  channel: process.env.CHANNEL || undefined,
  // The made-up names lead to this computer.
  args: [
    "--no-sandbox",
    `--host-resolver-rules=MAP ${state.care} 127.0.0.1, MAP ${state.login} 127.0.0.1`,
  ],
});

const oneTimeCode = (secret, step) => {
  let bits = "";
  for (const letter of secret)
    bits += "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
      .indexOf(letter)
      .toString(2)
      .padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((byte) => parseInt(byte, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", key).update(counter).digest();
  const number = digest.readUInt32BE(digest[19] & 15) & 0x7fffffff;
  return String(number % 1000000).padStart(6, "0");
};

const signIn = async (login) => {
  const account = state.accounts[login];
  const context = await browser.newContext({
    // The certificate comes from the installation's own authority.
    ignoreHTTPSErrors: true,
    viewport: { width: 1000, height: 1000 },
    timezoneId: "Asia/Kolkata",
  });
  context.setDefaultTimeout(30000);
  const page = await context.newPage();
  await page.goto(`https://${state.care}/`, { waitUntil: "networkidle" });
  await page.getByText("SYNTHETIC DATA").waitFor();
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    page.getByRole("button", { name: "Sign in" }).click(),
  ]);
  await popup.locator("#username").fill(login);
  await popup.locator("#password").fill(account.password);
  await popup.locator("#kc-login").click();
  const fresh = popup.locator("#password-new");
  const choose = page.getByRole("heading", { name: "Choose a site" });
  // The window closes on its own once the person is known.
  await Promise.race([fresh.waitFor().catch(() => choose.waitFor()), choose.waitFor()]);
  if (!popup.isClosed() && (await fresh.count())) {
    account.password = randomBytes(12).toString("hex");
    await fresh.fill(account.password);
    await popup.locator("#password-confirm").fill(account.password);
    await popup.locator("[type=submit]").first().click();
    keep();
  }
  await choose.waitFor();
  // Until somebody names the place, only its number is shown.
  await page.getByRole("button", { name: /^(Site |Practice centre)/ }).click();
  await page.getByRole("heading", { name: "Your workspace" }).waitFor();
  const at = (name, value) =>
    page.locator(value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`);
  const tab = (name) => page.getByRole("button", { name, exact: true }).click();
  const says = (text) => page.getByText(text).first().waitFor();
  // Each code works once, so the next decision can have to wait for half a minute.
  const confirm = async (button) => {
    const [window] = await Promise.all([page.waitForEvent("popup"), button.click()]);
    const code = window.locator("#otp");
    const password = window.locator("#password");
    await code.or(password).first().waitFor();
    if (await password.count()) {
      if (await window.locator("#username").isVisible())
        await window.locator("#username").fill(login);
      await password.fill(account.password);
      await window.locator("#kc-login").click();
      await code.waitFor();
    }
    let step = Math.floor(Date.now() / 30000);
    if (step <= (account.step ?? 0)) {
      step = account.step + 1;
      await new Promise((next) => setTimeout(next, step * 30000 - Date.now() + 500));
    }
    account.step = step;
    keep();
    const closed = window.waitForEvent("close");
    await code.fill(oneTimeCode(account.secret, step));
    await window.locator("#kc-login").click();
    await closed;
  };
  return { page, at, tab, says, confirm };
};

const day = (more) => {
  const at = new Date(Date.now() + more * 86_400_000);
  return at.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
};

const parts = {
  // Two administrators name the place, see the notice, and give everybody access.
  people: async () => {
    const first = await signIn("admin.one");
    await first.tab("Setup");
    await first.at("usage-state", "none").waitFor();
    await first.at("usage-off").click();
    await first.at("usage-state", "off").waitFor();
    await first.at("edit").click();
    await first.at("field-place-name").fill("Practice centre");
    await first.at("field-brand-name").fill("Practice Care");
    await first.at("save-look").click();
    await first.at("saved", "look").waitFor();
    await first.tab("People");
    const wanted = Object.entries(state.accounts).filter(([, one]) => one.role);
    for (const [login, one] of wanted) {
      await first.at("field-name").fill(one.name);
      await first.at("field-account").fill(one.id);
      await first.at("field-role").selectOption(one.role);
      await first.at("field-until").fill(day(30));
      await first.at("field-reason").fill("Practice shift");
      await first.at("ask").click();
      await first.at("request", one.id).waitFor();
      console.log(`Asked for ${login}.`);
    }
    const second = await signIn("admin.two");
    await second.tab("People");
    for (const [login, one] of wanted) {
      await second.at("request", one.id).waitFor();
      await second.at("field-decision-reason").fill("Known here");
      await second.confirm(second.at("approve", one.id));
      await second.at("grant", `${one.id}/${one.role}/active`).waitFor();
      console.log(`Approved ${login}.`);
    }
  },

  stock: async () => {
    const { at, tab } = await signIn("warehouse");
    await tab("Deliveries");
    for (const code of ["DIALYZER", "TUBING"]) {
      await at("field-item-code").fill(code);
      await at("field-item-base").fill("each");
      await at("save-item").click();
      await at("saved", "item").waitFor();
      await at("field-unit").getByText(`${code}, each`).waitFor({ state: "attached" });
    }
    await at("field-source").fill("Made-up supplier");
    await at("field-reference").fill("NOTE-1");
    for (const [n, unit, quantity, lot, labels] of [
      ["1", "DIALYZER, each", "3", "LOT-D", "PRACTICE-1 PRACTICE-2 PRACTICE-3"],
      ["2", "TUBING, each", "20", "LOT-T", ""],
    ]) {
      await at("field-unit").selectOption({ label: unit });
      await at("field-quantity").fill(quantity);
      await at("field-lot").fill(lot);
      await at("field-expiry").fill("2099-01-31");
      await at("field-labels").fill(labels);
      await at("add-line").click();
      await at("line", n).waitFor();
    }
    await at("save-delivery").click();
    await at("saved", "delivery").waitFor();
  },

  shift: async () => {
    const technician = await signIn("technician");
    await technician.tab("Centre");
    await technician.at("start", "blocked").first().waitFor();
    await technician.at("field-meter").selectOption({ label: "tds, RO-A" });
    await technician.at("field-value").fill("21");
    await technician.at("field-unit").fill("ppm");
    await technician.at("save-reading").click();
    await technician.at("check", "tds/read").waitFor();
    // A good reading is not enough. Somebody has to release the loop.
    await technician.at("start", "blocked").first().waitFor();
    const water = await signIn("water");
    await water.tab("Centre");
    await water.at("check", "tds/read").waitFor();
    await water.at("field-release-reason").fill("Practice check");
    await water.confirm(water.at("release"));
    await water.at("saved", "loops").waitFor();

    const nurse = await signIn("nurse");
    await nurse.tab("Roster");
    const rows = [1, 2].map(
      (n) => `PRACTICE-${n},${state.site},${day(0)},AM,MADE-UP-${n},HD,SELF`,
    );
    await nurse.at("roster-file").setInputFiles({
      name: "practice.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(
        `source_booking_id,site_code,service_date,shift_code,patient_ref,booked_service,payer_code\n${rows.join("\n")}\n`,
      ),
    });
    await nurse.page.locator('[data-stat-accepted="2"]').waitFor();
    await nurse.at("roster-commit").click();
    await nurse.says("Committed 2 booking(s)");
    for (const n of [1, 2]) {
      await nurse.at("booking-id", `PRACTICE-${n}`).click();
      const bay = nurse.at("roster-station-select").locator("option", { hasText: `Bay ${n}` });
      await nurse.at("roster-station-select").selectOption(await bay.getAttribute("value"));
      await nurse.at("roster-confirm").check();
      await nurse.at("roster-start").click();
      await nurse.says(`Started PRACTICE-${n}`);
      await nurse.at("roster-open-scan").click();
      await nurse.page.getByRole("heading", { name: `Scan for PRACTICE-${n}` }).waitFor();
      await nurse
        .at("scan-recipe-select")
        .locator("option")
        .first()
        .waitFor({ state: "attached" });
      await nurse.at("scan-serial-input").fill(`PRACTICE-${n}`);
      await nurse.page.keyboard.press("Enter");
      await nurse.at("scan-serial-view", `PRACTICE-${n}`).waitFor();
      await nurse.at("scan-lot-input").fill("LOT-T");
      await nurse.page.keyboard.press("Enter");
      await nurse.at("scan-component-qty").fill("1");
      await nurse.at("scan-add-component").click();
      await nurse.at("scan-submit").click();
      await nurse.at("recorded-use-id").waitFor();
      await nurse.page.getByRole("button", { name: "Back to roster" }).click();
      await nurse.at("roster-end-session").click();
      await nurse.says(`Recorded completed for PRACTICE-${n}`);
    }
  },

  // After an upgrade or a restore: the same people see the same, and no more.
  look: async () => {
    const nurse = await signIn("nurse");
    await nurse.tab("Roster");
    await nurse.at("booking-id", "PRACTICE-2").click();
    await nurse.says("Completed");
    await nurse.page.locator("header").getByText("Practice Care").waitFor();
    const read = (path) =>
      nurse.page.evaluate(
        async (path) => (await fetch(`/api/v1/${path}`)).status,
        path,
      );
    assert.deepEqual(
      [await read("stations"), await read("people"), await read("usage-reporting")],
      [200, 403, 403],
    );
    const admin = await signIn("admin.one");
    await admin.tab("Setup");
    await admin.at("usage-state", "off").waitFor();
  },

  // Nobody asked for this report. The weekly job made it.
  weekly: async () => {
    const { at, tab, says } = await signIn("manager");
    await tab("Weekly report");
    await says(/Week of \d{4}-\d\d-\d\d, revision 1/);
    await at("report").first().click();
    await says("Dialyzer scans in delivered sessions");
  },
};

try {
  await parts[part]();
  console.log(`${part}: done.`);
} catch (error) {
  for (const context of browser.contexts())
    for (const page of context.pages())
      console.error(
        page.url().split("?")[0],
        (await page.locator("body").innerText().catch(() => "")).slice(0, 2500),
      );
  throw error;
} finally {
  await browser.close();
}
