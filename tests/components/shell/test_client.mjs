import test from "node:test";
import assert from "node:assert/strict";
import { apiPost, ApiFailure } from "../../../web/dist/generated/client.js";

test("CSV requests carry current CSRF and same-origin credentials", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async (path, options) => {
      assert.equal(path, "/api/v1/rosters/preview");
      assert.equal(options.credentials, "same-origin");
      assert.equal(options.headers["x-csrf-token"], "current-token");
      assert.equal(options.headers["content-type"], "text/csv");
      assert.equal(options.body, "synthetic,csv\n");
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    };
    assert.deepEqual(await apiPost("/api/v1/rosters/preview", "current-token", "synthetic,csv\n", "text/csv"), { ok: true });
    globalThis.fetch = async () => new Response(null, { status: 403 });
    await assert.rejects(apiPost("/api/v1/rosters/preview", "old-token"), (error) => error instanceof ApiFailure && error.status === 403);
  } finally {
    globalThis.fetch = original;
  }
});
