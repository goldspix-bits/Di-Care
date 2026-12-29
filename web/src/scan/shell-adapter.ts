import {
  findLots,
  readKits,
  readReceipt,
  readSerial,
  readUse,
  recordUse,
  replaceDialyzer,
  type KitList,
  type LotList,
  type SerialView,
} from "../generated/client.js";
import {
  endedHere,
  readOrCopy,
  sendOrSave,
  waitsFor,
  watchTablet,
} from "../offline/offline.js";
import { same } from "../offline/tablet.js";
import { unansweredOf } from "../shell/unanswered.js";
import { mountScan, type ScanState } from "./scan.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellScanOperations = {
  submit: ShellOperation;
  receipt: ShellOperation;
  sessionId?: string;
  sessionVersion?: number;
  ended?: boolean;
  serial?: string;
  csrf?: () => string;
  owner?: string;
};

export function mountScanFromShell(
  root: HTMLElement,
  operations: ShellScanOperations,
): () => void {
  const controller = new AbortController();
  const getCsrf = (): string => operations.csrf?.() ?? "";

  // A connection that hangs must not hold the screen.
  const within = (seconds: number): AbortSignal =>
    AbortSignal.any([controller.signal, AbortSignal.timeout(seconds * 1000)]);

  const unmount = mountScan(root, {
    unanswered: unansweredOf<ScanState>("scan", operations.owner),
    sessionId: operations.sessionId ?? "",
    sessionVersion: operations.sessionVersion ?? 1,
    ended: operations.ended ?? false,
    ...(operations.serial ? { serial: operations.serial } : {}),
    readKits: () =>
      readOrCopy<KitList & { copied?: boolean }>(
        (signal) => readKits({ signal }),
        ({ kits }) => ({ kits, copied: true }),
        controller.signal,
      ),
    readSerial: ({ serial }) =>
      readOrCopy<SerialView & { copied?: boolean }>(
        (signal) => readSerial({ serial, signal }),
        ({ serials }) => {
          const found = serials.find((one) => same(one.serial, serial));
          return found && { ...found, copied: true };
        },
        controller.signal,
      ),
    findLots: ({ code }) =>
      readOrCopy<LotList & { copied?: boolean }>(
        (signal) => findLots({ code, signal }),
        (copy) => {
          const lots = copy.lots.filter((lot) => lot.lot_code === code.trim());
          return lots.length ? { lots, copied: true } : undefined;
        },
        controller.signal,
      ),
    recordUse: ({ session_id, key, version, body }) => {
      const csrf = getCsrf();
      return sendOrSave(
        key,
        { kind: "use", session_id, request: body },
        (signal) => recordUse({ session_id, key, version, csrf, body, signal }),
        controller.signal,
      );
    },
    replaceDialyzer: (input) =>
      replaceDialyzer({
        ...input,
        csrf: getCsrf(),
        signal: within(30),
      }),
    waitsHere: waitsFor,
    endedHere,
    watchHere: watchTablet,
    readUse: ({ session_id }) => readUse({ session_id, signal: within(15) }),
    readReceipt: ({ key }) => readReceipt({ key, signal: within(15) }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
