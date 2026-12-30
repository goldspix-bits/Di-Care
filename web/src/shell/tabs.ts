export type Tabs = { changed: () => void; close: () => void };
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
 * All tabs of a browser share one session. When one of them changes the person or
 * the place, `left` runs in every other one, so that it can take down what it shows.
 *
 * A change is told in two ways, because an older browser or a full storage can take one
 * of them away. Removing a mark from the storage needs no room, but the mark has to be
 * there first. While it cannot be kept, a tab without a channel cannot tell this page, so
 * it shows nothing once somebody goes to another one.
 */
export function watchTabs(
  left: () => void,
  open = () => new BroadcastChannel(NAME),
  find: () => Here = () => window,
): Tabs {
  const here = find();
  let channel: BroadcastChannel | null = null;
  try {
    channel = open();
    channel.onmessage = left;
  } catch {
    // The storage is left.
  }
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
    if (event.key === NAME && event.newValue === null) left();
  };
  const look = (): void => {
    // Another window can be used while this one is still in sight.
    const used = page.visibilityState === "visible" && page.hasFocus();
    if (!marked() && !used) left();
  };
  marked();
  here.addEventListener("storage", heard);
  here.addEventListener("blur", look);
  page.addEventListener("visibilitychange", look);
  // A page that never had the focus is not told that it lost it.
  const timer = setInterval(look, 1000);
  return {
    changed: () => {
      channel?.postMessage("changed");
      try {
        here.localStorage.removeItem(NAME);
      } catch {
        // The others look after themselves.
      }
      marked();
    },
    close: () => {
      channel?.close();
      channel = null;
      clearInterval(timer);
      here.removeEventListener("storage", heard);
      here.removeEventListener("blur", look);
      page.removeEventListener("visibilitychange", look);
    },
  };
}
