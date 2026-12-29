export type Tabs = { changed: () => void; close: () => void };
/** `alone` says that nobody told it, and that somebody may be in another window. */
type Left = (alone: boolean) => void;
type Here = {
  localStorage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  document: Pick<
    Document,
    "visibilityState" | "hasFocus" | "addEventListener" | "removeEventListener"
  >;
  addEventListener: Window["addEventListener"];
  removeEventListener: Window["removeEventListener"];
};
const NAME = "di-care-session";

/**
 * An older browser tells its other tabs when something is removed from its storage.
 * Removing needs no room, but the mark has to be there first. While it cannot be kept,
 * nobody can tell this page, so it shows nothing once somebody goes to another one.
 */
function withoutChannel(left: Left, here: Here): Tabs {
  const page = here.document;
  const marked = (): boolean => {
    try {
      const store = here.localStorage;
      if (store.getItem(NAME) === null) store.setItem(NAME, "open");
      return true;
    } catch {
      return false;
    }
  };
  const heard = (event: StorageEvent): void => {
    if (event.key === NAME && event.newValue === null) left(false);
  };
  const look = (): void => {
    // Another window can be used while this one is still in sight.
    const used = page.visibilityState === "visible" && page.hasFocus();
    if (!marked() && !used) left(true);
  };
  marked();
  here.addEventListener("storage", heard);
  here.addEventListener("blur", look);
  page.addEventListener("visibilitychange", look);
  // A page that never had the focus is not told that it lost it.
  const timer = setInterval(look, 1000);
  return {
    changed: () => {
      try {
        here.localStorage.removeItem(NAME);
      } catch {
        // The others look after themselves.
      }
      marked();
    },
    close: () => {
      clearInterval(timer);
      here.removeEventListener("storage", heard);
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
  left: Left,
  open = () => new BroadcastChannel(NAME),
  here: () => Here = () => window,
): Tabs {
  let channel: BroadcastChannel;
  try {
    channel = open();
  } catch {
    return withoutChannel(left, here());
  }
  channel.onmessage = () => left(false);
  let closed = false;
  return {
    changed: () => closed || channel.postMessage("changed"),
    close: () => {
      closed = true;
      channel.close();
    },
  };
}
