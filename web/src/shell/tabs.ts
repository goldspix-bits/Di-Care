export type Tabs = { changed: () => void; close: () => void };
type Here = {
  localStorage: Pick<Storage, "setItem" | "removeItem">;
  document: Pick<
    Document,
    "visibilityState" | "hasFocus" | "addEventListener" | "removeEventListener"
  >;
  addEventListener: Window["addEventListener"];
  removeEventListener: Window["removeEventListener"];
};
const NAME = "di-care-session";

/** An older browser tells its other tabs when something is stored or removed. */
function throughStorage(left: () => void, here: Here): Tabs {
  const { localStorage: store } = here;
  // It is there before it is needed. Removing it needs no room, and is told as well.
  store.setItem(NAME, "open");
  const heard = (event: StorageEvent): void => {
    if (event.key === NAME) left();
  };
  here.addEventListener("storage", heard);
  return {
    changed: () => {
      store.removeItem(NAME);
      try {
        store.setItem(NAME, "open");
      } catch {
        // The others were told already.
      }
    },
    close: () => here.removeEventListener("storage", heard),
  };
}

/** Nobody can tell this page, so it shows nothing once somebody goes to another one. */
function whenLeft(left: () => void, here: Here): Tabs {
  const page = here.document;
  const look = (): void => {
    // Another window can be used while this one is still in sight.
    if (page.visibilityState !== "visible" || !page.hasFocus()) left();
  };
  page.addEventListener("visibilitychange", look);
  here.addEventListener("blur", look);
  // A page that never had the focus is not told that it lost it.
  const timer = setInterval(look, 1000);
  return {
    changed: () => {},
    close: () => {
      clearInterval(timer);
      here.removeEventListener("blur", look);
      page.removeEventListener("visibilitychange", look);
    },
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
  let channel: BroadcastChannel;
  try {
    channel = open();
  } catch {
    try {
      return throughStorage(left, here());
    } catch {
      return whenLeft(left, here());
    }
  }
  channel.onmessage = left;
  let closed = false;
  return {
    changed: () => closed || channel.postMessage("changed"),
    close: () => {
      closed = true;
      channel.close();
    },
  };
}
