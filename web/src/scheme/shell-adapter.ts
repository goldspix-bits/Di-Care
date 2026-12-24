import {
  listSchemeFiles,
  readSchemeFile,
  sendSchemeFile,
} from "../generated/client.js";
import { mountScheme } from "./scheme.js";

export function mountSchemeFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountScheme(root, {
    me,
    can,
    read: () => listSchemeFiles({ signal }),
    open: (import_id) => readSchemeFile({ import_id, signal }),
    send: (input) => sendSchemeFile({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
