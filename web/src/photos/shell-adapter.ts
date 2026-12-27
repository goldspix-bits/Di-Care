import {
  endPhone,
  enrolPhone,
  listPhotos,
  readBot,
  readPhoto,
  readRoster,
  recordReading,
  reviewPhoto,
  sendTestMessage,
} from "../generated/client.js";
import { shrink } from "../expenses/photo.js";
import type { SelectedSession } from "../shell/shell.js";
import { mountPhones } from "./phones.js";
import { mountPhotos } from "./photos.js";

type Options = {
  csrf: () => string;
  can: (action: string) => boolean;
  me: string;
  openScan?: (session: SelectedSession) => void;
};

function today(): string {
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

export function mountPhotosFromShell(
  root: HTMLElement,
  { csrf, can, me, openScan }: Options,
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountPhotos(root, {
    me,
    can,
    read: () => listPhotos({ signal }),
    running: async () => {
      const page = await readRoster({
        service_date: today(),
        limit: 100,
        signal,
      });
      return page.sessions.filter((session) => session.state === "started");
    },
    propose: async ({ body, ...input }) =>
      readPhoto({ ...input, body: await shrink(body), csrf: csrf(), signal }),
    review: (input) => reviewPhoto({ ...input, csrf: csrf(), signal }),
    record: (input) => recordReading({ ...input, csrf: csrf(), signal }),
    message: async ({ body, ...input }) =>
      sendTestMessage({
        ...input,
        body: await shrink(body),
        csrf: csrf(),
        signal,
      }),
    openScan: (session, serial) =>
      openScan?.({
        session_id: session.session_id,
        version: session.version,
        service_date: session.service_date,
        ended: session.state !== "started",
        label: session.patient_ref,
        serial,
      }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}

export function mountPhonesFromShell(
  root: HTMLElement,
  { csrf, me }: Options,
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountPhones(root, {
    me,
    read: () => readBot({ signal }),
    enrol: (input) => enrolPhone({ ...input, csrf: csrf(), signal }),
    end: (input) => endPhone({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
