import assert from "node:assert/strict";
import test from "node:test";

Object.assign(process.env, {
  DEMO_GATE: "off",
  DEMO_OTP: "x",
  DI_CARE_DEMO_ORIGIN: "https://demo.example",
  API_UPSTREAM: "http://api:8766",
  SIGN_IN_UPSTREAM: "http://signin:8080",
});
const { carriesFile, code, route } =
  await import("../../../tools/demo/public/gate.mjs");
const at = (method, path) =>
  route(method, new URL(path, "https://demo.example"))?.hostname;
const realm = "/realms/di-care-demo/";

test("the codes follow RFC 6238", () => {
  assert.equal(code("12345678901234567890", 59), "287082");
  assert.equal(code("12345678901234567890", 20000000000), "353130");
});

test("only the sign-in itself reaches the sign-in service", () => {
  assert.equal(at("GET", realm + "protocol/openid-connect/auth?a=b"), "signin");
  assert.equal(at("POST", realm + "login-actions/authenticate"), "signin");
  assert.equal(at("GET", "/resources/abc/login/style.css"), "signin");
  for (const path of [
    "/admin",
    "/realms/master/protocol/openid-connect/token",
    realm + "account",
    realm + "login-actions/required-action",
    realm + "login-actions/reset-credentials",
    realm + "protocol/openid-connect/auth?kc_action=UPDATE_PASSWORD",
    realm + "protocol/openid-connect/auth?%6bc_action=UPDATE_PASSWORD",
    "/resources/..%2f..%2fadmin",
    "/health",
    "/metrics",
  ])
    assert.equal(at("GET", path), undefined, path);
  assert.equal(at("POST", "/resources/x"), undefined);
});

test("no picture or file passes, whatever it is called", () => {
  const json = { "content-type": "application/json" };
  for (const path of [
    "/api/v1/photos",
    "/api/v1/evidence",
    "/api/v1/bot/messages",
    "/api/v1/camera-trial/ro-display/images",
  ])
    assert.ok(carriesFile("POST", path, json), path);
  const csv = { "content-type": "text/csv" };
  assert.ok(carriesFile("POST", "/api/v1/scheme-files", csv));
  assert.ok(carriesFile("POST", "/api/v1/x", { "content-length": "4" }));
  assert.ok(!carriesFile("POST", "/api/v1/photos/1/review", json));
  assert.ok(!carriesFile("GET", "/api/v1/photos", {}));
  const form = { "content-type": "application/x-www-form-urlencoded" };
  assert.ok(!carriesFile("POST", "/api/v1/auth/login", form));
});

test("the public guide requires an explicit demo password and escapes it", async () => {
  const { guide } = await import("../../../tools/demo/public/gate.mjs");
  const saved = process.env.PUBLIC_DEMO_PASSWORD;
  try {
    delete process.env.PUBLIC_DEMO_PASSWORD;
    assert.doesNotMatch(guide("test"), /id="pass"/);
    process.env.PUBLIC_DEMO_PASSWORD = "<demo>&";
    const html = guide("test");
    assert.match(html, /&lt;demo&gt;&amp;/);
    assert.match(html, /script nonce="test"/);
    assert.match(html, /not the login password/);
    assert.equal(html.match(/<tr>/g).length, 12);
  } finally {
    if (saved === undefined) delete process.env.PUBLIC_DEMO_PASSWORD;
    else process.env.PUBLIC_DEMO_PASSWORD = saved;
  }
});

test("request limits isolate visitors and reset next minute", async () => {
  const { limiter } = await import("../../../tools/demo/public/gate.mjs");
  const allow = limiter();
  for (let i = 0; i < 600; i++) assert.ok(allow("a", 100));
  assert.equal(allow("a", 100), false);
  assert.ok(allow("b", 100));
  assert.ok(allow("a", 60000));
});
