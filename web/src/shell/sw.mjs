// Opens the page while no server answers. It keeps only the page itself, which
// the page puts there as one set (see offline/page.ts). It never sees /api.
const PAGE = "di-care-page";
const PATIENCE = 5000;
// After one silence, the other files of the page do not wait as well.
let silentUntil = 0;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) =>
  event.waitUntil(self.clients.claim()),
);
self.addEventListener("fetch", (event) => {
  const { request } = event;
  const { origin, pathname } = new URL(request.url);
  if (
    request.method !== "GET" ||
    request.headers.has("x-keep-page") ||
    origin !== self.location.origin ||
    !(pathname === "/" || pathname.startsWith("/assets/"))
  )
    return;
  event.respondWith(
    (async () => {
      const kept = async () => (await caches.open(PAGE)).match(pathname);
      if (Date.now() < silentUntil) {
        const found = await kept();
        if (found) return found;
      }
      try {
        const answer = await fetch(request, {
          signal: AbortSignal.timeout(PATIENCE),
        });
        if (answer.status < 500) return answer;
        return (await kept()) ?? answer;
      } catch (error) {
        const found = await kept();
        if (!found) throw error;
        silentUntil = Date.now() + 15_000;
        return found;
      }
    })(),
  );
});
