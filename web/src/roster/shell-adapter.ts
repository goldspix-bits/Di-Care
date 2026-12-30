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
import {
  endAfterUses,
  markHere,
  perhapsEnded,
  readingsWait,
  sendReadingsFirst,
  told,
  watchTablet,
} from "../offline/offline.js";
import { parseScopedPreview } from "./contract.js";
import type { SelectedSession } from "../shell/shell.js";
import { judged, unansweredOf } from "../shell/unanswered.js";
import {
  mountRoster,
  type OpenedDraft,
  type UnansweredCard,
  type UnansweredFile,
} from "./roster.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellRosterOperations = {
  preview: (csv: string) => Promise<unknown>;
  commit: ShellOperation;
  start: ShellOperation;
  outcome: ShellOperation;
  csrf?: () => string;
  owner?: string;
  selected?: SelectedSession;
  openScan?: (session: SelectedSession) => void;
};

// The ends that went out, also before the screen was left.
const sent = new Set<string>();

export function mountRosterFromShell(
  root: HTMLElement,
  operations: ShellRosterOperations,
): () => void {
  const controller = new AbortController();
  const getCsrf = (): string => operations.csrf?.() ?? "";

  // A connection that hangs must not hold a screen. A lost answer can be asked again.
  const within = (seconds: number): AbortSignal =>
    AbortSignal.any([controller.signal, AbortSignal.timeout(seconds * 1000)]);

  const { openScan, selected } = operations;

  const unmount = mountRoster(root, {
    unanswered: unansweredOf<UnansweredCard>("roster", operations.owner),
    unansweredFile: unansweredOf<UnansweredFile>(
      "roster-file",
      operations.owner,
    ),
    openedSupplies: unansweredOf<OpenedDraft>(
      "roster-opened",
      operations.owner,
    ),
    readingsWait,
    watchHere: watchTablet,
    every: (milliseconds, action) => {
      const timer = setInterval(action, milliseconds);
      return () => clearInterval(timer);
    },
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
        signal: within(30),
      }),
    readRoster: async ({ service_date, cursor, limit }) => {
      const asked = markHere();
      const page = await readRoster({
        service_date,
        cursor,
        limit,
        signal: within(15),
      });
      await told(page.sessions, asked);
      return page;
    },
    readStations: () => readStations({ signal: within(15) }),
    readHistory: (input) =>
      readBookingHistory({ ...input, signal: within(15) }),
    checkDialyzer: (input) => checkDialyzer({ ...input, signal: within(15) }),
    start: async ({ session_id, key, version, body }) => {
      await sendReadingsFirst();
      const found = await startSession({
        session_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: within(30),
      });
      await told([found.session]);
      return found;
    },
    finish: async ({ session_id, key, version, body }) => {
      // What was sent once can have arrived, so it is only repeated.
      if (!sent.has(key)) await endAfterUses(session_id, body.occurred_at);
      sent.add(key);
      try {
        const found = await finishSession({
          session_id,
          key,
          version,
          csrf: getCsrf(),
          body,
          signal: within(30),
        });
        await told([found.session]);
        return found;
      } catch (error) {
        // It can have ended there. The next answer about it says so, or not.
        if (!judged(error)) await perhapsEnded(session_id, body.occurred_at);
        throw error;
      }
    },
    closeUndelivered: ({ booking_id, key, version, body }) =>
      recordUndelivered({
        booking_id,
        key,
        version,
        csrf: getCsrf(),
        body,
        signal: within(30),
      }),
    readReceipt: ({ key }) => readReceipt({ key, signal: within(15) }),
    readSerial: ({ serial }) => readSerial({ serial, signal: within(15) }),
    findLots: ({ code }) => findLots({ code, signal: within(15) }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
