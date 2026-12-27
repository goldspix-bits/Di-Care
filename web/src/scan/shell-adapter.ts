import {
  findLots,
  readKits,
  readReceipt,
  readSerial,
  readUse,
  recordUse,
  replaceDialyzer,
} from "../generated/client.js";
import {
  readOrCopy,
  sendOrSave,
  waitsFor,
  watchTablet,
} from "../offline/offline.js";
import { same } from "../offline/tablet.js";
import { mountScan } from "./scan.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellScanOperations = {
  submit: ShellOperation;
  receipt: ShellOperation;
  sessionId?: string;
  sessionVersion?: number;
  ended?: boolean;
  serial?: string;
  csrf?: () => string;
};

export function mountScanFromShell(
  root: HTMLElement,
  operations: ShellScanOperations,
): () => void {
  const controller = new AbortController();
  const getCsrf = (): string => operations.csrf?.() ?? "";

  const unmount = mountScan(root, {
    sessionId: operations.sessionId ?? "",
    sessionVersion: operations.sessionVersion ?? 1,
    ended: operations.ended ?? false,
    ...(operations.serial ? { serial: operations.serial } : {}),
    readKits: () =>
      readOrCopy(
        (signal) => readKits({ signal }),
        ({ kits }) => ({ kits }),
        controller.signal,
      ),
    readSerial: ({ serial }) =>
      readOrCopy(
        (signal) => readSerial({ serial, signal }),
        ({ serials }) => serials.find((one) => same(one.serial, serial)),
        controller.signal,
      ),
    findLots: ({ code }) =>
      readOrCopy(
        (signal) => findLots({ code, signal }),
        (copy) => {
          const lots = copy.lots.filter((lot) => lot.lot_code === code.trim());
          return lots.length ? { lots } : undefined;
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
        signal: controller.signal,
      }),
    waitsHere: waitsFor,
    watchHere: watchTablet,
    readUse: ({ session_id }) =>
      readUse({ session_id, signal: controller.signal }),
    readReceipt: ({ key }) => readReceipt({ key, signal: controller.signal }),
  });

  return () => {
    controller.abort();
    unmount();
  };
}
