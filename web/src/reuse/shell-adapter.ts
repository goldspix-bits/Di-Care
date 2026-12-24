import {
  decideReusePolicy,
  discardDialyzer,
  endReusePolicy,
  readDisputes,
  readReusePolicies,
  recordReleaseTest,
  requestReusePolicy,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountReuse } from "./reuse.js";

export function mountReuseFromShell(
  root: HTMLElement,
  options: { csrf: () => string; can: (action: string) => boolean; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, can, me } = options;
  const unmount = mountReuse(root, {
    me,
    can,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    readPolicies: () => readReusePolicies({ signal }),
    readDisputes: () => readDisputes({ signal }),
    request: (input) => requestReusePolicy({ ...input, csrf: csrf(), signal }),
    decide: (input) => decideReusePolicy({ ...input, csrf: csrf(), signal }),
    end: (input) => endReusePolicy({ ...input, csrf: csrf(), signal }),
    test: (input) => recordReleaseTest({ ...input, csrf: csrf(), signal }),
    discard: (input) => discardDialyzer({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
