export type Tabs = { changed: () => void; close: () => void };
type Here = Pick<Window, "addEventListener" | "removeEventListener"> & {
  localStorage: Pick<Storage, "setItem">;
};
const NAME = "di-care-session";

/** An older browser tells its other tabs when something is stored. */
function throughStorage(left: () => void, here: Here): Tabs {
  const heard = (event: StorageEvent): void => {
    if (event.key === NAME) left();
  };
  here.addEventListener("storage", heard);
  return {
    // Only a new value is told to the others.
    changed: () =>
      here.localStorage.setItem(NAME, `${Date.now()}/${Math.random()}`),
    close: () => here.removeEventListener("storage", heard),
  };
}

/**
 * All tabs of a browser share one session. When one of them changes the person or
 * the place, `left` runs in every other one, so that it can take down what it shows.
 */
export function watchTabs(
  left: () => void,
  open = () => new BroadcastChannel(NAME),
  here: () => Here = () => window,
): Tabs {
  let channel: BroadcastChannel | null = null;
  try {
    channel = open();
    channel.onmessage = left;
  } catch {
    try {
      return throughStorage(left, here());
    } catch {
      // The server still refuses what a page of an earlier session asks for.
    }
  }
  return {
    changed: () => channel?.postMessage("changed"),
    close: () => {
      channel?.close();
      channel = null;
    },
  };
}
