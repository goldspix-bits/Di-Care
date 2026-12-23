import {
  commitRoster,
  findLots,
  finishSession,
  readReceipt,
  readRoster,
  readSerial,
  readStations,
  recordUndelivered,
  startSession,
} from "../generated/client.js";
import { parseScopedPreview } from "./contract.js";
import { mountRoster } from "./roster.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellRosterOperations = {
  preview: (csv: string) => Promise<unknown>;
  commit: ShellOperation;
  start: ShellOperation;
  outcome: ShellOperation;
  csrf?: () => string;
};

export function mountRosterFromShell(
  root: HTMLElement,
  operations: ShellRosterOperations,
): () => void {
  const controller = new AbortController();
  const getCsrf = (): string => operations.csrf?.() ?? "";

  const unmount = mountRoster(root, {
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
    start: ({ session_id, key, version, body }) =>
      startSession({
        session_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: controller.signal,
      }),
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
