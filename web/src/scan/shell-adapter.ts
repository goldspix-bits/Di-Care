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
  changedHere,
  endedHere,
  learn,
  readOrCopy,
  sendOrSave,
  takenHere,
  waitsFor,
  watchTablet,
} from "../offline/offline.js";
import { same } from "../offline/tablet.js";
import type { Looked } from "../offline/types.js";
import { unansweredOf } from "../shell/unanswered.js";
import { formatStockError, refusedDialyzer } from "./contract.js";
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

// How each dialyzer was when somebody here looked it up, also before leaving the screen.
const looks = new Map<string, Looked>();
const lookOf = (serial: string) => looks.get(serial.trim().toUpperCase());

/** After an answer about a use, the list on this tablet is old for that dialyzer. */
async function learning<T>(serial: string, answer: Promise<T>): Promise<T> {
  try {
    const found = await answer;
    await learn(serial, null);
    return found;
  } catch (error) {
    if (refusedDialyzer(formatStockError(error))) await learn(serial, null);
    throw error;
  }
}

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
    readSerial: async ({ serial }) => {
      const view = await readOrCopy<SerialView & { copied?: boolean }>(
        async (signal) => {
          const view = await readSerial({ serial, signal });
          await learn(view.serial, view);
          return view;
        },
        ({ serials }) => {
          const found = serials.find((one) => same(one.serial, serial));
          return found && { ...found, copied: true };
        },
        controller.signal,
      );
      looks.set(view.serial.trim().toUpperCase(), { view, at: Date.now() });
      return view;
    },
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
        (signal) =>
          learning(
            body.serial,
            recordUse({ session_id, key, version, csrf, body, signal }),
          ),
        controller.signal,
        undefined,
        lookOf(body.serial),
      );
    },
    replaceDialyzer: (input) =>
      learning(
        input.body.serial,
        replaceDialyzer({ ...input, csrf: getCsrf(), signal: within(30) }),
      ),
    waitsHere: waitsFor,
    endedHere,
    takenHere,
    changedHere: (serial) => {
      const seen = lookOf(serial);
      return seen !== undefined && changedHere(seen);
    },
    watchHere: watchTablet,
    readUse: ({ session_id }) => readUse({ session_id, signal: within(15) }),
    readReceipt: ({ key }) => readReceipt({ key, signal: within(15) }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
