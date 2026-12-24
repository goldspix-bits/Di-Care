import assert from "node:assert/strict";
import test from "node:test";
import { createPage, settle, type FakeElement } from "../testing/page.ts";
import type { CameraOperations } from "./camera.ts";

const { mountCameras } = await import("./camera.ts");
const image = {
  image_id: "i-1",
  taken_at: "2026-12-24T12:00:00Z",
  outcome: "read",
  value: "42.5",
  by_hand: "42.5",
  by_hand_at: "2026-12-24T11:55:00Z",
  same: true,
};
const trial = {
  camera: "ro-1",
  meter_id: "m-1",
  unit: "ppm",
  every_minutes: 60,
  images: [image, { ...image, outcome: "ambiguous", value: null, same: null }],
  gaps: ["2026-12-24T09:00:00Z"],
  compared: 1,
  exact: 1,
};

async function setup(trials: unknown[], canSend: boolean) {
  const { page, root } = createPage();
  mountCameras(root, {
    me: "me",
    canSend,
    read: async () => ({ trials }),
    send: async () => ({ outcome: "read" }),
  } as unknown as CameraOperations);
  await settle();
  return page;
}

test("a camera stands beside the readings by hand and never replaces them", async () => {
  const page = await setup([trial], false);
  assert.match(page.textContent, /Keep writing down every reading/);
  assert.match(page.textContent, /2 pictures.*Nothing came 1 times/);
  assert.match(page.textContent, /reading by hand: 1 of 1/);
  assert.match(page.textContent, /in doubt, no value kept, by hand 42\.5 ppm/);
  assert.equal(page.querySelector("input") as FakeElement | null, null);
});

test("a place without a camera says so", async () => {
  const page = await setup([], true);
  assert.match(page.textContent, /No camera is part of the trial here/);
});
