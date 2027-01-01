// Offline support: the page, its Python files and Pyodide are kept after the first visit.
// Code and data are fetched fresh when online (so deploys show up at once) and from the cache when not.
const CACHE = "draw-seven-v1";
self.addEventListener("install", (e) => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const cdn = url.hostname === "cdn.jsdelivr.net";
  if (url.origin !== location.origin && !cdn) return;
  if (cdn) {                                   // versioned Pyodide files never change: cache first
    e.respondWith(caches.open(CACHE).then(async (c) => (await c.match(req)) || fetch(req).then((r) => { c.put(req, r.clone()); return r; })));
    return;
  }
  e.respondWith(fetch(req).then((r) => { if (r.ok) caches.open(CACHE).then((c) => c.put(req, r.clone())); return r; })
    .catch(() => caches.match(req, { ignoreSearch: true })));
});
