const CACHE = "stroomprijzen-v447";
const ASSETS = [
  "./",
  "./index.html",
  "./manifest.json?v=447",
  "./favicon.svg?v=447",
  "./css/style.css?v=447",
  "./js/app.js?v=447",
  "./js/prices.js?v=447",
  "./js/car-state.js?v=447",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.endsWith("/leap-status.json") || url.pathname.endsWith("/actual/c10.json") || url.pathname.endsWith("/desired/c10.json") || url.pathname.endsWith("/tesla-status.json") || url.pathname.endsWith("/slim-state.json") || url.pathname.endsWith("/solaredge-status.json") || url.pathname.endsWith("/accu-status.json") || url.pathname.endsWith("/accu-history.json") || url.pathname.endsWith("/solar-forecast.json") || url.pathname.endsWith("/solaredge-history.json")) return;
  // cache: "reload" -> HTTP-cache van GitHub Pages (max-age=600) wordt omzeild;
  // altijd de verse versie ophalen; de SW-cache is alleen offline-fallback
  if (request.mode === "navigate" || url.pathname.endsWith("/index.html") || url.pathname === "/") {
    event.respondWith(
      fetch(request, { cache: "reload" })
        .then(async (response) => {
          const cache = await caches.open(CACHE);
          await cache.put(request, response.clone());
          return response;
        })
        .catch(() =>
          caches.match(request).then((cached) => cached || caches.match("./index.html"))
        )
    );
    return;
  }
  event.respondWith(
    fetch(request, { cache: "reload" })
      .then(async (response) => {
        if (response.ok) {
          const cache = await caches.open(CACHE);
          await cache.put(request, response.clone());
        }
        return response;
      })
      .catch(() => caches.match(request))
  );
});
