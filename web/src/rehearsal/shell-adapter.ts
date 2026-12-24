import { rehearsePackage, rehearseShare } from "../generated/client.js";
import { mountRehearsal } from "./rehearsal.js";

export function mountRehearsalFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const unmount = mountRehearsal(root, {
    me: options.me,
    share: (body) => rehearseShare({ body, csrf: options.csrf(), signal }),
    pack: (body) => rehearsePackage({ body, csrf: options.csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
