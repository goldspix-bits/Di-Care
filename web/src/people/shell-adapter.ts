import {
  decideAccess,
  endAccess,
  readPeople,
  requestAccess,
  requestHeadOffice,
} from "../generated/client.js";
import { stepUp } from "../shell/step-up.js";
import { mountPeople } from "./people.js";

export function mountPeopleFromShell(
  root: HTMLElement,
  options: { csrf: () => string; me: string },
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  const { csrf, me } = options;
  const unmount = mountPeople(root, {
    me,
    confirm: (action, object_ref) => stepUp(csrf(), action, object_ref),
    readPeople: () => readPeople({ signal }),
    requestAccess: (input) => requestAccess({ ...input, csrf: csrf(), signal }),
    requestHeadOffice: (input) =>
      requestHeadOffice({ ...input, csrf: csrf(), signal }),
    decideAccess: (input) => decideAccess({ ...input, csrf: csrf(), signal }),
    endAccess: (input) => endAccess({ ...input, csrf: csrf(), signal }),
  });
  return () => {
    controller.abort();
    unmount();
  };
}
