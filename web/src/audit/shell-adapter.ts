import { searchAudit } from "../generated/client.js";
import { mountAudit } from "./audit.js";

export function mountAuditFromShell(root: HTMLElement): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountAudit(root, {
    search: (asked) => searchAudit({ ...asked, signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
