import test from "node:test";
import assert from "node:assert/strict";
import { apiGet, apiPost, ApiFailure, showing } from "../../../web/dist/generated/client.js";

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

test("each question names the session that its page shows", async () => {
  const original = globalThis.fetch;
  const asked = [];
  let gone = 0;
  try {
    globalThis.fetch = async (_, options) => {
      asked.push(options.headers["x-session-view"]);
      return Response.json({}, { status: 200 });
    };
    await apiGet("/api/v1/me");
    showing("first", () => (gone += 1));
    await apiGet("/api/v1/me");
    assert.deepEqual(asked, [undefined, "first"]);
    // Another tab has changed the person or the site.
    globalThis.fetch = async () => Response.json({ code: "session_changed" }, { status: 409 });
    await assert.rejects(apiGet("/api/v1/me"), (error) => error.status === 409);
    assert.equal(gone, 1);
    showing("");
    await assert.rejects(apiGet("/api/v1/me"));
    assert.equal(gone, 1);
  } finally {
    showing("");
    globalThis.fetch = original;
  }
});
