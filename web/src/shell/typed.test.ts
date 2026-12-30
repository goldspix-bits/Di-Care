import assert from "node:assert/strict";
import test from "node:test";

import { above, createTyped } from "./typed.ts";

function setup() {
  const state = { now: 0, holds: ["a"] };
  const typed = createTyped(
    () => state.now,
    () => state.holds,
  );
  const later = () => {
    state.now += 60_000;
    state.holds = [`hold-${state.now}`];
  };
  return { typed, later };
}

test("a value keeps the time and the stops of when it was first typed", () => {
  const { typed, later } = setup();
  typed.note("0.4");
  const first = typed.of("0.4");
  assert.deepEqual(first, {
    captured_at: "1970-01-01T00:00:00.000Z",
    known_holds: ["a"],
  });
  for (const same of ["0.4 ", "0.40", "0.", "0.4", "00.4"]) {
    later();
    typed.note(same);
  }
  assert.deepEqual(typed.of("0.40"), first);
});

test("another value is another reading, and so is one that is typed after a save", () => {
  const { typed, later } = setup();
  typed.note("0.4");
  later();
  typed.note("0.5");
  assert.equal(typed.of("0.5").captured_at, "1970-01-01T00:01:00.000Z");
  assert.deepEqual(typed.of("0.5").known_holds, ["hold-60000"]);
  // As numbers of this language they would be the same.
  typed.note("10000000000.000001");
  later();
  typed.note("10000000000.000002");
  assert.equal(
    typed.of("10000000000.000002").captured_at,
    "1970-01-01T00:02:00.000Z",
  );
  // Nothing says when this one was read. The oldest time is the safe one.
  assert.equal(typed.of("0.7").captured_at, "1970-01-01T00:00:00.000Z");
  later();
  typed.note("");
  typed.note("0.4");
  assert.equal(typed.of("0.4").captured_at, "1970-01-01T00:03:00.000Z");
});

test("each stop is named once, and none if nobody told one", () => {
  const some = createTyped(
    () => 0,
    () => ["a", "b", "a"],
  );
  some.note("1");
  assert.deepEqual(some.of("1").known_holds, ["a", "b"]);
  const none = createTyped(
    () => 0,
    () => [],
  );
  none.note("1");
  assert.ok(!("known_holds" in none.of("1")));
});

test("a value is compared with its limit exactly", () => {
  for (const [value, limit] of [
    ["10000000000.000002", "10000000000.000001"],
    ["50.1", "50"],
    ["100", "50"],
    ["0.5", "0.25"],
    ["051", "50.00"],
  ] as const) {
    assert.equal(above(value, limit), true, value);
    assert.equal(above(limit, value), false, value);
  }
  assert.equal(above("50.0", "50"), false);
  assert.equal(above("0", "0.00"), false);
});

test("a value belongs to the meter that it was entered for", () => {
  const { typed, later } = setup();
  // The value can come first. Then the meter that is chosen has it.
  typed.note("9", "");
  assert.equal(typed.moved("one"), false);
  const first = typed.of("9", "one");
  assert.equal(typed.moved("one"), false);
  // After a save that failed, another meter needs its own value and its own time.
  later();
  assert.equal(typed.moved("two"), true);
  typed.note("9", "two");
  assert.notDeepEqual(typed.of("9", "two"), first);
});

test("a value typed before any meter belongs to the first one chosen", () => {
  const { typed, later } = setup();
  typed.note("9", "");
  assert.equal(typed.moved("one"), false);
  assert.equal(typed.moved("one"), false);
  later();
  // Nothing was saved in between.
  assert.equal(typed.moved("two"), true);
  assert.equal(typed.moved("two"), false);
  typed.note("9", "two");
  assert.equal(typed.of("9", "two").captured_at, "1970-01-01T00:01:00.000Z");
});

test("a meter that is only half typed takes no value", () => {
  const { typed, later } = setup();
  typed.note("9", "");
  assert.equal(typed.moved(""), false);
  const first = typed.of("9", "");
  assert.equal(typed.moved("one"), false);
  assert.deepEqual(typed.of("9", "one"), first);
  // While the next one is typed, the value is still that of the last one.
  later();
  assert.equal(typed.moved(""), false);
  typed.note("9.0", "");
  typed.of("9", "");
  assert.equal(typed.moved("one"), false);
  assert.equal(typed.moved(""), false);
  assert.equal(typed.moved("two"), true);
});
