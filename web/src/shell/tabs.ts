export type Tabs = { changed: () => void; close: () => void };

/**
 * All tabs of a browser share one session. When one of them changes the person or
 * the place, `left` runs in every other one, so that it can take down what it shows.
 */
export function watchTabs(
  left: () => void,
  open = () => new BroadcastChannel("di-care-session"),
): Tabs {
  let channel: BroadcastChannel | null = null;
  try {
    channel = open();
    channel.onmessage = left;
  } catch {
    // The server still refuses what a page of an earlier session asks for.
  }
  return {
    changed: () => channel?.postMessage("changed"),
    close: () => {
      channel?.close();
      channel = null;
    },
  };
}
