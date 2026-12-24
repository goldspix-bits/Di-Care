import assert from "node:assert/strict";
import test from "node:test";
import type { Kept, Profile } from "./people.ts";

const { createPeople, LASTS, TRIES } = await import("./people.ts");
const context = { operator_id: "op", site_id: "site", entity_id: null };
const blair: Profile = {
  name: "Blair",
  context,
  place: "Site 1",
  account_id: "account-b",
  me: "person-b",
  actions: { "session.record_use": true },
};
function setup() {
  const rows = new Map<string, Kept>();
  const clock = { time: 1_000 };
  const people = createPeople(
    {
      all: async () => [...rows.values()],
      put: async (person) => void rows.set(person.id, person),
      drop: async (id) => void rows.delete(id),
      close: () => undefined,
    },
    () => clock.time,
  );
  return { people, rows, clock };
}

test("a code opens its person, and is not stored", async () => {
  const { people, rows } = setup();
  await people.remember(blair, "271828");
  const [kept] = [...rows.values()];
  assert.ok(!JSON.stringify(kept).includes("271828"));
  assert.equal(await people.open(kept!.id, "271829"), null);
  assert.equal((await people.open(kept!.id, "271828"))?.name, "Blair");
  assert.equal(rows.get(kept!.id)?.wrong, 0);
});

test("the fifth wrong code in a row removes the person", async () => {
  const { people, rows } = setup();
  await people.remember(blair, "271828");
  const id = [...rows.keys()][0]!;
  for (let n = 0; n < TRIES; n++)
    assert.equal(await people.open(id, "000000"), null);
  assert.equal(rows.size, 0);
  assert.equal(await people.open(id, "271828"), null);
});

test("a code ends after three days, and new rights give no more time", async () => {
  const { people, rows, clock } = setup();
  await people.remember(blair, "271828");
  const id = [...rows.keys()][0]!;
  clock.time += LASTS - 1;
  await people.update({ ...blair, name: "Other", actions: {} });
  const found = await people.open(id, "271828");
  assert.deepEqual([found?.name, found?.actions], ["Blair", {}]);
  clock.time += 1;
  assert.equal(await people.open(id, "271828"), null);
  assert.equal(rows.size, 0);
});

test("a stopped tablet forgets the people of that place only", async () => {
  const { people, rows } = setup();
  const other = { ...context, entity_id: "entity" };
  await people.remember(blair, "271828");
  await people.remember({ ...blair, context: other }, "271828");
  await people.forgetPlace(context);
  assert.deepEqual(
    [...rows.values()].map((person) => person.context),
    [other],
  );
  await people.forget(other, "account-b");
  assert.equal(rows.size, 0);
});
