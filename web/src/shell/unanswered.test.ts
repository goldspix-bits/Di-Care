import assert from "node:assert/strict";
import test from "node:test";

const { judged, ownerOf, unansweredOf } = await import("./unanswered.ts");

const place = { operator_id: "o", site_id: "s", entity_id: "e", role: "nurse" };

test("a locked screen gives the same person their open commands back", () => {
  const mine = ownerOf("ana", place);
  unansweredOf<string>("roster", mine).set("A", "start");
  // Somebody else works on the same tablet in between.
  assert.equal(unansweredOf("roster", ownerOf("ben", place)).size, 0);
  const again = ownerOf("ana", { ...place });
  assert.equal(unansweredOf("roster", again).get("A"), "start");
  assert.equal(unansweredOf("scan", again).size, 0);
});

test("another centre or a missing owner never sees them", () => {
  unansweredOf<string>("roster", ownerOf("cy", place)).set("A", "start");
  const other = ownerOf("cy", { ...place, site_id: "s2" });
  assert.equal(unansweredOf("roster", other).size, 0);
  unansweredOf<string>("roster", undefined).set("A", "start");
  assert.equal(unansweredOf("roster", undefined).size, 0);
});

test("only an answer about the command itself settles a repeat", () => {
  for (const status of [400, 404, 409, 422])
    assert.equal(judged({ status, detail: null }), true, String(status));
  for (const status of [401, 403, 408, 425, 429, 500, 503])
    assert.equal(judged({ status, detail: null }), false, String(status));
  assert.equal(judged(new Error("Connection lost")), false);
  assert.equal(
    judged({ status: 409, detail: { code: "readings_unsent" } }),
    false,
  );
  assert.equal(
    judged({ status: 409, detail: { code: "use_after_end" } }),
    false,
  );
  assert.equal(
    judged({ status: 409, detail: { code: "store_unread" } }),
    false,
  );
});
