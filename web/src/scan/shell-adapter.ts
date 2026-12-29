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
  markHere,
  readOrCopy,
  recorded,
  savedHere,
  sendOrSave,
  takenHere,
  waitsFor,
  watchTablet,
} from "../offline/offline.js";
import { same } from "../offline/tablet.js";
import type { Looked } from "../offline/types.js";
import { judged, unansweredOf } from "../shell/unanswered.js";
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

/** After a use, or perhaps one, the list on this tablet is old for that dialyzer. */
async function learning<T extends object>(
  serial: string,
  session_id: string,
  answer: Promise<T>,
): Promise<T> {
  try {
    const found = await answer;
    // An entry that waits here says so by itself.
    if (savedHere(found)) return found;
    await learn(serial, null);
    await recorded(session_id);
    return found;
  } catch (error) {
    // The server may have carried out what nobody answered.
    if (!judged(error) || refusedDialyzer(formatStockError(error)))
      await learn(serial, null);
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
      const at = markHere();
      let copied: number | undefined;
      const view = await readOrCopy<SerialView & { copied?: boolean }>(
        async (signal) => {
          const view = await readSerial({ serial, signal });
          await learn(view.serial, view, at);
          return view;
        },
        ({ serials }) => {
          // It is as old as that copy, which another window can have changed since.
          copied = markHere();
          const found = serials.find((one) => same(one.serial, serial));
          return found && { ...found, copied: true };
        },
        controller.signal,
      );
      looks.set(view.serial.trim().toUpperCase(), { view, at: copied ?? at });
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
      return learning(
        body.serial,
        session_id,
        sendOrSave(
          key,
          { kind: "use", session_id, request: body },
          (signal) =>
            recordUse({ session_id, key, version, csrf, body, signal }),
          controller.signal,
          undefined,
          lookOf(body.serial),
        ),
      );
    },
    replaceDialyzer: (input) =>
      learning(
        input.body.serial,
        input.session_id,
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
    readUse: async ({ session_id }) => {
      const use = await readUse({ session_id, signal: within(15) });
      await recorded(session_id);
      return use;
    },
    readReceipt: ({ key }) => readReceipt({ key, signal: within(15) }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
