// The second factor of the synthetic account, typed into the provider's window.
import { createHmac } from "node:crypto";

const oneTimeCode = (step) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", "synthetic-otp-avery").update(counter).digest();
  const number = digest.readUInt32BE(digest[19] & 15) & 0x7fffffff;
  return String(number % 1000000).padStart(6, "0");
};

// Each code works once, so a second approval within the same half minute has to wait.
export const confirmAsAvery = async (popup) => {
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
  for (let tries = 0; tries < 2; tries++) {
    const step = Math.floor(Date.now() / 30000);
    const closed = popup.waitForEvent("close", { timeout: 60000 }).then(() => true);
    await code.fill(oneTimeCode(step));
    await popup.locator("#kc-login").click();
    const again = popup.getByText("Invalid authenticator code").waitFor();
    if (await Promise.race([closed, again.then(() => false, () => closed)])) return;
    closed.catch(() => {});
    await new Promise((next) => setTimeout(next, (step + 1) * 30000 - Date.now() + 500));
  }
  throw new Error("The second factor was refused twice");
};
