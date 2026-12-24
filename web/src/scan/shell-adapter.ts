import {
  findLots,
  readKits,
  readReceipt,
  readSerial,
  readUse,
  recordUse,
} from "../generated/client.js";
import { sendOrSave, waitsFor, watchTablet } from "../offline/offline.js";
import { mountScan } from "./scan.js";

type ShellOperation = (...args: never[]) => Promise<unknown>;

export type ShellScanOperations = {
  submit: ShellOperation;
  receipt: ShellOperation;
  sessionId?: string;
  sessionVersion?: number;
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
    readKits: () => readKits({ signal: controller.signal }),
    readSerial: ({ serial }) =>
      readSerial({ serial, signal: controller.signal }),
    findLots: ({ code }) => findLots({ code, signal: controller.signal }),
    recordUse: ({ session_id, key, version, body }) => {
      const csrf = getCsrf();
      return sendOrSave(
        key,
        { kind: "use", session_id, request: body },
        (signal) => recordUse({ session_id, key, version, csrf, body, signal }),
        controller.signal,
      );
    },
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
