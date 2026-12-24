// The second factor of the synthetic account, typed into the provider's window.
import { createHmac } from "node:crypto";

const oneTimeCode = (step) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", "synthetic-otp-avery").update(counter).digest();
  const number = digest.readUInt32BE(digest[19] & 15) & 0x7fffffff;
  return String(number % 1000000).padStart(6, "0");
};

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
  await code.fill(oneTimeCode(Math.floor(Date.now() / 30000)));
  await popup.locator("#kc-login").click();
};
