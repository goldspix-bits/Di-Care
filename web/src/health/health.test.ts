import assert from "node:assert/strict";
import test from "node:test";
import { readHealth } from "./health.ts";

test("reads a healthy response", async () => {
  const result = await readHealth(async (input) => {
    assert.equal(input, "/health");
    return Response.json({ status: "ok" });
  });
  assert.deepEqual(result, { status: "ok" });
});

test("rejects an unsuccessful response", async () => {
  await assert.rejects(
    readHealth(async () => new Response(null, { status: 503 })),
    /HTTP 503/,
  );
});

test("rejects an invalid payload", async () => {
  await assert.rejects(
    readHealth(async () => Response.json({ status: "unknown" })),
    /Invalid health response/,
  );
});
