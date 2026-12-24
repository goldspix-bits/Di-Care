import { importInvoices } from "../generated/client.js";
import { mountInvoices } from "./invoices.js";

export function mountInvoicesFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountInvoices(root, {
    me: options.me,
    send: (input) => importInvoices({ ...input, csrf: options.csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
