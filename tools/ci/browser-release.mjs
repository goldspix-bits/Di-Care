// Try to start sessions while a water loop is held, unknown or out of reach, and
// again after an authorised release. Runs after browser-shift.mjs, which left the
// first loop on hold. The rows are checked in tests/components/release-drill.
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const { meter } = JSON.parse(await control("/shift", "GET"));
  const drill = JSON.parse(await control("/drill/prepare"));
  const page = await open("avery");
  const at = (name, value) =>
    page.locator(value === undefined ? `[data-${name}]` : `[data-${name}="${value}"]`);
  const says = (text) => page.getByText(text).first().waitFor();
  const chosen = page.waitForResponse((r) => r.url().endsWith("/api/v1/me/context"));
  await page.getByRole("button", { name: /Entity 0/ }).click();
  const { csrf } = await (await chosen).json();
  const tab = (name) => page.getByRole("button", { name, exact: true }).click();

  // Past the screen, straight to the server.
  const post = (path, body, version = 1) =>
    page.evaluate(
      async ([url, token, content, match]) => {
        const response = await fetch(`/api/v1/${url}`, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-csrf-token": token,
            "idempotency-key": crypto.randomUUID(),
            "if-match": `"${match}"`,
          },
          body: JSON.stringify(content),
        });
        return [response.status, (await response.json()).code];
      },
      [path, csrf, body, version],
    );
  const get = (path) =>
    page.evaluate(async (url) => (await fetch(`/api/v1/${url}`)).json(), path);
  const startDirectly = async (booking, station) => {
    const { sessions } = await get(`rosters?service_date=${drill.day}`);
    const session = sessions.find((s) => s.source_booking_id === booking);
    const { stations } = await get("stations");
    const { loop_id, loop_version } = stations.find((s) => s.station_id === station);
    return post(
      `sessions/${session.session_id}/start`,
      {
        occurred_at: new Date().toISOString(),
        station_id: station,
        loop_id,
        loop_version,
        patient_confirmed: true,
      },
      session.version,
    );
  };

  const roster = async () => {
    await tab("Roster");
    await page.locator('[data-booking-id="DRILL-1"]').waitFor();
  };
  const choose = async (booking, station) => {
    await at("booking-id", booking).click();
    await at("roster-station-select").selectOption(station);
    await at("roster-confirm").check();
  };
  const started = async (booking) => {
    await at("roster-start").click();
    await says(`Started ${booking}`);
  };
  const centre = async (station, state) => {
    await tab("Centre");
    await page
      .locator(`[data-station="${station}"] [data-start="${state}"]`)
      .waitFor();
  };

  await tab("Roster");
  await at("roster-file").setInputFiles({
    name: "drill.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(drill.roster),
  });
  await page.locator('[data-stat-accepted="4"]').waitFor();
  await at("roster-commit").click();
  await says("Committed 4 booking(s)");

  // On hold: refused on the screen and by the server. The other loop still works.
  await centre(drill.station, "blocked");
  await centre(drill.other_station, "allowed");
  await roster();
  await choose("DRILL-2", drill.station);
  await at("loop-readiness", "held").waitFor();
  assert.equal(await at("roster-start").isDisabled(), true);
  assert.deepEqual(await startDirectly("DRILL-2", drill.station), [409, "release_held"]);
  await choose("DRILL-1", drill.other_station);
  await started("DRILL-1");

  // A normal reading does not end the hold, and a nurse cannot either.
  await centre(drill.station, "blocked");
  await at("field-meter").fill(meter);
  await at("field-value").fill("12");
  await at("field-unit").fill("ppm");
  await at("save-reading").click();
  await says("A reading never ends a hold.");
  const view = await get(`loops/${drill.loop}`);
  assert.equal(view.readiness, "held");
  assert.equal(view.holds.length, 1);
  assert.deepEqual(
    await post(
      `loops/${drill.loop}/release`,
      {
        released_at: new Date().toISOString(),
        policy_revision: view.policy_revision,
        readings: view.checks.map((check) => check.reading_id),
        proof_id: crypto.randomUUID(),
        reason: "lab_check",
      },
      view.loop_version,
    ),
    [403, "forbidden"],
  );
  await centre(drill.station, "blocked");

  // The authorised release shows itself, and the first loop can be used again.
  await control("/drill/release");
  await centre(drill.station, "allowed");
  assert.equal(await at("hold").count(), 0);
  await roster();
  await choose("DRILL-2", drill.station);
  await started("DRILL-2");

  // The other loop's writer is silent. A hold may exist that nobody knows.
  await control("/drill/silence_writer");
  await centre(drill.other_station, "blocked");
  await centre(drill.station, "allowed");
  await roster();
  await choose("DRILL-4", drill.other_station);
  await at("loop-readiness", "unknown").waitFor();
  assert.equal(await at("roster-start").isDisabled(), true);
  assert.deepEqual(await startDirectly("DRILL-4", drill.other_station), [
    409,
    "release_unknown",
  ]);

  // The network goes away with a start on its way. Nothing may look started. A hold
  // comes in the meantime, so the same request is refused afterwards.
  await choose("DRILL-3", drill.station);
  await at("loop-readiness", "released").waitFor();
  const shown = () =>
    page
      .locator('[data-booking-id="DRILL-3"] [data-session-state]')
      .getAttribute("data-session-state");
  const sent = [];
  page.on("request", (r) => {
    if (!r.url().endsWith("/start")) return;
    const { "idempotency-key": key, "if-match": version } = r.headers();
    assert.ok(key && version, "A start needs its key and its version");
    sent.push([r.method(), r.url(), key, version, r.postData()]);
  });
  await page.context().setOffline(true);
  await at("roster-start").click();
  await at("roster-action-error").waitFor();
  assert.equal(await page.getByText("Started DRILL-3").count(), 0);
  assert.equal(await shown(), "draft");
  await control("/drill/high_reading");
  await page.context().setOffline(false);
  // Each start uses up its look at the chair, so the repeat needs another one.
  const again = page.getByRole("button", { name: "Retry start (same key)" });
  assert.equal(await again.isDisabled(), true);
  await at("roster-confirm").check();
  const refused = page.waitForResponse((r) => r.url().endsWith("/start"));
  await again.click();
  const answer = await refused;
  assert.deepEqual([answer.status(), (await answer.json()).code], [409, "release_held"]);
  // It was the same command, not a new one that happened to be refused as well.
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[1], sent[0]);
  await at("roster-action-error").waitFor();
  assert.equal(await page.getByText("Started DRILL-3").count(), 0);
  assert.equal(await shown(), "draft");
  await centre(drill.station, "blocked");
  await at("hold", drill.loop).waitFor();

  await writeFile("/browser/release-evidence.json", await control("/drill/evidence"));
  console.log("Refused every start without a valid release, on the screen and at the server.");
});
