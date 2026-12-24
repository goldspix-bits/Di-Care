import { addWalkIn, decideMatch, readWalkIns } from "../generated/client.js";
import { mountWalkIns } from "./walkins.js";

export function mountWalkInsFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, me } = options;
  const unmount = mountWalkIns(root, {
    me,
    read: () => readWalkIns({ signal }),
    add: (input) => addWalkIn({ ...input, csrf: csrf(), signal }),
    decide: (input) => decideMatch({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
