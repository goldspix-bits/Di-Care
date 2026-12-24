import assert from "node:assert/strict";
import test from "node:test";

const { pageFiles } = await import("./page.ts");

test("the page is kept with everything that it imports", async () => {
  const files: Record<string, string> = {
    "/assets/main.js": 'import { a } from "./a/one.js";\nimport "./two.js";',
    "/assets/a/one.js":
      'export { b } from "../two.js";\nconst c = await import("./three.js");',
    "/assets/two.js": 'const text = "no import";',
    "/assets/a/three.js": 'import { a } from "./one.js";',
  };
  assert.deepEqual(await pageFiles(async (path) => files[path]!), [
    "/",
    "/assets/main.js",
    "/assets/a/one.js",
    "/assets/two.js",
    "/assets/a/three.js",
  ]);
});
