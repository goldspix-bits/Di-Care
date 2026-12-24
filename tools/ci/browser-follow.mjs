// Follow one missed session: the care team opens it, the manager proposes a date but
// cannot end it, and the care team confirms. Checked in tests/components/followup-ui.
import assert from "node:assert/strict";
import { control, open, run } from "./browser-open.mjs";

await run(async () => {
  const drill = JSON.parse(await control("/follow/prepare"));
  const enter = async (name) => {
    const page = await open(name);
    const chosen = page.waitForResponse((r) => r.url().endsWith("/api/v1/me/context"));
    await page.getByRole("button", { name: new RegExp(`Entity ${drill.entity}`) }).click();
    const { csrf } = await (await chosen).json();
    const at = (field, value) =>
      page.locator(value === undefined ? `[data-${field}]` : `[data-${field}="${value}"]`);
    const tab = (label) => page.getByRole("button", { name: label, exact: true }).click();
    return { page, at, tab, csrf };
  };
  const due = `${Number(drill.next.slice(0, 4)) + 1}-01-01T08:00`;

  const nurse = await enter("avery");
  await nurse.tab("Roster");
  await nurse.at("roster-file").setInputFiles({
    name: "follow.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(drill.roster),
  });
  await nurse.page.locator('[data-stat-accepted="3"]').waitFor();
  await nurse.at("roster-commit").click();
  await nurse.at("booking-id", "LOST-1").click();
  await nurse.at("roster-undelivered-select").selectOption("missed");
  await nurse.at("roster-undelivered-reason").fill("patient_absent");
  await nurse.at("roster-undelivered-submit").click();
  await nurse.page.getByText("Recorded missed for LOST-1").waitFor();

  await nurse.tab("Follow-up");
  await nurse.at("pick", "LOST-1").check();
  await nurse.at("field-incident-reason").fill("No transport");
  await nurse.at("field-incident-action").fill("Call the family");
  await nurse.at("owner-me", "incident").click();
  await nurse.at("field-due-incident").fill(due);
  assert.equal(await nurse.at("pick", "LOST-1").isChecked(), true);
  await nurse.at("save-incident").click();
  await nurse.at("saved", "lost").waitFor();
  await nurse.at("lost", "LOST-1").waitFor({ state: "detached" });

  // The manager plans, and is refused past the screen as well.
  const manager = await enter("blair");
  await manager.tab("Follow-up");
  await manager.at("follow", "LOST-1").click();
  await manager.at("care-team-only").waitFor();
  assert.equal(await manager.at("save-end").count(), 0);
  const denied = await manager.page.evaluate(async (token) => {
    const { follow_ups: found } = await (await fetch("/api/v1/follow-ups")).json();
    const answer = await fetch(`/api/v1/follow-ups/${found[0].follow_up_id}/resolve`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-csrf-token": token,
        "idempotency-key": crypto.randomUUID(),
      },
      body: JSON.stringify({
        resolved_at: new Date().toISOString(),
        previous_revision: found[0].revision,
        resolution: "done",
        reason: "checked",
      }),
    });
    return answer.status;
  }, manager.csrf);
  assert.equal(denied, 403);
  await manager.at("field-next-action").fill("Confirm the date");
  await manager.at("field-next-date").fill(drill.next);
  await manager.at("owner-me", "next").click();
  await manager.at("field-due-next").fill(due);
  await manager.at("save-plan").click();
  await manager.at("saved", "detail").waitFor();
  await manager.at("follow-state", "proposed").waitFor();

  // The nurse sees the next shift, chooses its booking and ends the follow-up.
  await nurse.at("refresh").click();
  await nurse.at("follow", "LOST-1").click();
  await nurse.at("follow-state", "proposed").waitFor();
  await nurse.at("field-next-date").fill(drill.next);
  const options = nurse.at("field-next-session").locator("option");
  await options.nth(1).waitFor({ state: "attached" });
  assert.deepEqual(await options.allInnerTexts(), ["Not known yet", "NEXT-1, AM"]);
  await nurse.at("field-next-session").selectOption({ label: "NEXT-1, AM" });
  await nurse.at("field-end-resolution").selectOption("rebooked");
  await nurse.at("field-end-reason").fill("Family agreed");
  await nurse.at("save-end").focus();
  await nurse.page.keyboard.press("Enter");
  await nurse.at("follow-state", "rebooked").waitFor();
  await nurse.at("original", "LOST-1").waitFor();
  await nurse.at("replacement", "NEXT-1").waitFor();
  assert.equal(await nurse.at("step").count(), 3);
  await nurse.page.screenshot({ path: "/browser/follow-up.png", fullPage: true });

  // The new booking keeps its way back to the original one.
  await nurse.tab("Roster");
  await nurse.at("roster-date").fill(drill.next);
  await nurse.at("booking-id", "NEXT-1").click();
  await nurse.at("roster-history", "2").getByText("LOST-1, missed. The original booking.").waitFor();
  await nurse.page.screenshot({ path: "/browser/moved.png", fullPage: true });

  await manager.at("refresh").click();
  await manager.page.getByText("No open follow-ups.").waitFor();
  await manager.at("follow-state", "rebooked").waitFor();
  await manager.at("save-plan").waitFor({ state: "detached" });

  // A patient comes without a booking. The answer to that is lost once.
  await manager.tab("Walk-ins");
  await manager.page.getByText("None is waiting.").waitFor();
  await manager.at("field-day").fill(drill.day);
  await manager.at("field-patient").fill("SYN-F3");
  await manager.at("field-shift").selectOption("AM");
  await manager.at("field-service").selectOption("HD");
  await manager.at("field-payer").selectOption("PAYER");
  await manager.at("field-reason").fill("Transferred today");
  let sent = 0;
  await manager.page.route("**/api/v1/walk-ins", async (route) => {
    if (route.request().method() !== "POST" || sent++) return route.continue();
    assert.equal((await route.fetch()).status(), 201);
    return route.abort();
  });
  await manager.at("add", "true").click();
  await manager.at("unanswered", "add").waitFor();
  await manager.at("retry", "add").click();
  await manager.at("walk-in", "SYN-F3").waitFor();

  // The booking arrives with the next file. It waits, and never doubles the session.
  await nurse.tab("Roster");
  await nurse.at("roster-file").setInputFiles({
    name: "late.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(drill.late),
  });
  await nurse.page.locator('[data-stat-accepted="1"]').waitFor();
  await nurse.at("roster-commit").click();
  await nurse.page.getByText("1 of them may be a walk-in already").waitFor();
  await manager.at("look", "true").click();
  await manager.at("waiting", "LATE-3").waitFor();
  await manager.page.screenshot({ path: "/browser/walk-ins.png", fullPage: true });
  await manager.at("field-reason-LATE-3").fill("Checked with patient");
  await manager.at("same", "LATE-3").click();
  await manager.at("walk-in", "SYN-F3").getByText("Booking LATE-3.").waitFor();

  await control("/follow/verify");
  console.log("Followed one missed session to its new date, ended by the care team only.");
  console.log("Treated a patient without a booking once, although the booking arrived later.");
});
