/**
 * Keeps this page on a tablet that was set up, so that it opens in an outage.
 * All files are replaced together, or none. So versions never mix.
 */
export async function keepPage(): Promise<void> {
  if (!globalThis.isSecureContext || !navigator.serviceWorker) return;
  await navigator.serviceWorker.register("/sw.js");
  const files = new Set(["/"]);
  for (const { name } of performance.getEntriesByType("resource")) {
    const { origin, pathname } = new URL(name);
    if (origin === location.origin && pathname.startsWith("/assets/"))
      files.add(pathname);
  }
  await (
    await caches.open("di-care-page")
  ).addAll(
    // The service worker lets these through, so each file comes from the server.
    [...files].map(
      (path) => new Request(path, { headers: { "x-keep-page": "1" } }),
    ),
  );
}
