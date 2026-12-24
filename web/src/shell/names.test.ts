import assert from "node:assert/strict";
import test from "node:test";
import { createPage } from "../testing/page.ts";

const { assets, byName, keepNames, named, people } = await import("./names.ts");
const { createWork } = await import("./work.ts");
const NURSE = "cc032b10-6814-5988-9a1b-f23b845116c8";
const METER = "687d433f-4285-59d5-a541-56a33fe0a603";

test("a name stands in place of its number until the place changes", () => {
  const text = `Owner ${NURSE}, meter ${METER}.`;
  assert.equal(named(text), text);
  keepNames({
    people: [{ person_id: NURSE, name: "Nurse Demo", role: "capture" }],
    assets: [{ asset_id: METER, kind: "meter", name: "Water meter" }],
  });
  assert.equal(named(text), "Owner Nurse Demo, meter Water meter.");
  assert.deepEqual(assets("meter"), [[METER, "Water meter"]]);
  assert.deepEqual(assets("station"), []);
  assert.deepEqual(
    byName(["Bay 10", "Bay 2"], (one) => one),
    ["Bay 2", "Bay 10"],
  );

  const { root } = createPage();
  const work = createWork(root, {
    render: () => {},
    look: async () => {},
    refusals: {},
    me: NURSE,
  });
  const held = { owner: "", due: "" };
  const row = work.ownerFields("next", held, false);
  assert.match(row.textContent ?? "", /Nurse Demo/);
  assert.ok(row.querySelector("select"));

  keepNames(null);
  assert.equal(named(text), text);
  assert.deepEqual(people(), []);
  assert.equal(
    work.ownerFields("next", held, false).querySelector("select"),
    null,
  );
});
