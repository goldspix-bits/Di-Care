const PAGE = "di-care-page";
const IMPORT = /(?:from|import)\s*\(?\s*"(\.{1,2}\/[^"]+)"/g;

/** Every file that the page needs, found by following its imports. */
export async function pageFiles(
  read: (path: string) => Promise<string>,
): Promise<string[]> {
  const files = new Set(["/assets/main.js"]);
  // A set also visits what is added to it on the way.
  for (const path of files)
    for (const [, name] of (await read(path)).matchAll(IMPORT))
      files.add(new URL(name!, `https://page${path}`).pathname);
  return ["/", ...files];
}

/**
 * Keeps this page on a tablet that was set up, so that it opens in an outage.
 * All files are replaced together, or none. So versions never mix.
 */
export async function keepPage(): Promise<void> {
  if (!globalThis.isSecureContext || !navigator.serviceWorker) return;
  await navigator.serviceWorker.register("/sw.js");
  // The service worker lets these through, so each file comes from the server.
  const get = (path: string) =>
    fetch(path, { headers: { "x-keep-page": "1" }, cache: "no-store" });
  const answers = new Map<string, Response>();
  const files = await pageFiles(async (path) => {
    const answer = await get(path);
    if (!answer.ok) throw new Error(`No ${path}`);
    answers.set(path, answer.clone());
    return answer.text();
  });
  const start = await get("/");
  if (!start.ok) throw new Error("No page");
  answers.set("/", start);
  const cache = await caches.open(PAGE);
  // Everything is here before the first file is replaced.
  await Promise.all(files.map((path) => cache.put(path, answers.get(path)!)));
}
