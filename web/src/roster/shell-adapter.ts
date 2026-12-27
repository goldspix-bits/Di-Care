import {
  checkDialyzer,
  commitRoster,
  findLots,
  finishSession,
  readBookingHistory,
  readReceipt,
  readRoster,
  readSerial,
  readStations,
  recordUndelivered,
  startSession,
} from "../generated/client.js";
import { sendReadingsFirst } from "../offline/offline.js";
import { parseScopedPreview } from "./contract.js";
import type { SelectedSession } from "../shell/shell.js";
import { mountRoster } from "./roster.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellRosterOperations = {
  preview: (csv: string) => Promise<unknown>;
  commit: ShellOperation;
  start: ShellOperation;
  outcome: ShellOperation;
  csrf?: () => string;
  selected?: SelectedSession;
  openScan?: (session: SelectedSession) => void;
};

export function mountRosterFromShell(
  root: HTMLElement,
  operations: ShellRosterOperations,
): () => void {
  const controller = new AbortController();
  const getCsrf = (): string => operations.csrf?.() ?? "";

  const { openScan, selected } = operations;

  const unmount = mountRoster(root, {
    initialServiceDate: selected?.service_date,
    initialSessionId: selected?.session_id,
    openScan: openScan
      ? (session) =>
          openScan({
            session_id: session.session_id,
            version: session.version,
            service_date: session.service_date,
            ended: session.state !== "started",
            label: `${session.source_booking_id} · ${session.patient_ref}`,
          })
      : undefined,
    preview: async ({ content }) => {
      const raw = await operations.preview(content);
      return parseScopedPreview(raw);
    },
    commit: ({ source_date, occurred_at, key, checksum, body }) =>
      commitRoster({
        source_date,
        occurred_at,
        key,
        checksum,
        csrf: getCsrf(),
        body,
        signal: controller.signal,
      }),
    readRoster: ({ service_date, cursor, limit }) =>
      readRoster({
        service_date,
        cursor,
        limit,
        signal: controller.signal,
      }),
    readStations: () => readStations({ signal: controller.signal }),
    readHistory: (input) =>
      readBookingHistory({ ...input, signal: controller.signal }),
    checkDialyzer: (input) =>
      checkDialyzer({ ...input, signal: controller.signal }),
    start: async ({ session_id, key, version, body }) => {
      await sendReadingsFirst();
      return startSession({
        session_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: controller.signal,
      });
    },
    finish: ({ session_id, key, version, body }) =>
      finishSession({
        session_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: controller.signal,
      }),
    closeUndelivered: ({ booking_id, key, version, body }) =>
      recordUndelivered({
        booking_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: controller.signal,
      }),
    readReceipt: ({ key }) => readReceipt({ key, signal: controller.signal }),
    readSerial: ({ serial }) =>
      readSerial({ serial, signal: controller.signal }),
    findLots: ({ code }) => findLots({ code, signal: controller.signal }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
