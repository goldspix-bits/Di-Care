import assert from "node:assert/strict";
import test from "node:test";
import { newKey } from "./keys.ts";

test("keys differ and are valid without randomUUID as well", () => {
  const source = {
    getRandomValues: <T extends ArrayBufferView>(into: T): T =>
      globalThis.crypto.getRandomValues(into as never),
  };
  const found = new Set(
    Array.from({ length: 50 }, () => newKey(source as unknown as Crypto)),
  );
  assert.equal(found.size, 50);
  for (const key of [...found, newKey()])
    assert.match(
      key,
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
});
