/* donsFitnessPal service worker — offline shell.
 *
 * Strategy:
 *  - Page navigations: network first; on failure fall back to the last
 *    successfully loaded page, then to /offline.
 *  - Pinned CDN scripts (Tailwind, htmx, Alpine, Lucide): stale-while-revalidate.
 *  - Local /static assets: cache first, filled on miss.
 *  - Everything else (HTMX partials, JSON endpoints, POSTs): network only.
 */
const VERSION = "v1";
const SHELL_CACHE = `dfp-shell-${VERSION}`;
const ASSET_CACHE = `dfp-assets-${VERSION}`;

const SHELL_URLS = [
  "/offline",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
];

const CDN_HOSTS = new Set([
  "cdn.tailwindcss.com",
  "unpkg.com",
  "cdn.jsdelivr.net",
]);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_URLS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== SHELL_CACHE && k !== ASSET_CACHE)
          .map((k) => caches.delete(k)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  // Page navigations: network first, cached page, then the offline shell.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          // Keep the freshest page around as an offline fallback.
          const copy = res.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put("/offline", copy));
          return res;
        })
        .catch(async () => {
          const cached = await caches.match(req);
          return (await cached) || (await caches.match("/offline"));
        }),
    );
    return;
  }

  // Pinned CDN scripts: stale-while-revalidate.
  if (CDN_HOSTS.has(url.hostname)) {
    event.respondWith(
      caches.open(ASSET_CACHE).then(async (cache) => {
        const hit = await cache.match(req);
        const network = fetch(req)
          .then((res) => {
            if (res.ok) cache.put(req, res.clone());
            return res;
          })
          .catch(() => null);
        return hit || (await network) || Response.error();
      }),
    );
    return;
  }

  // Local static assets: cache first, fill on miss.
  if (url.origin === self.location.origin && url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(ASSET_CACHE).then((cache) => cache.put(req, copy));
        }
        return res;
      })),
    );
  }
  // Everything else (HTMX partials, JSON, forms): pass through to network.
});