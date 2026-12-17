/* CareFlow service worker.
 * Queue data must always be live, so pages and /api are never cached: they go
 * to the network every time. Only the look of the app (CSS, fonts, icons,
 * scripts) is cached so it opens fast, plus an "offline" page shown when the
 * phone can't reach the clinic server. Bump VERSION when static files change.
 */
var VERSION = "careflow-v1";
var OFFLINE_URL = "/offline";
var PRECACHE = [
  OFFLINE_URL,
  "/static/css/app.css",
  "/static/js/careflow.js",
  "/static/fonts/inter-latin-wght-normal.woff2",
  "/static/fonts/material-symbols-outlined.woff2",
  "/static/img/favicon.svg",
  "/static/img/icons/icon-192.png"
];

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(VERSION).then(function (c) { return c.addAll(PRECACHE); })
    .then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== VERSION; })
      .map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Page loads: always the network; the offline page if the server is unreachable.
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(function () { return caches.match(OFFLINE_URL); }));
    return;
  }
  // Static files: cache first, then refresh the cache in the background.
  if (url.pathname.indexOf("/static/") === 0) {
    event.respondWith(caches.open(VERSION).then(function (cache) {
      return cache.match(req).then(function (hit) {
        var net = fetch(req).then(function (res) {
          if (res.ok) cache.put(req, res.clone());
          return res;
        });
        return hit || net;
      });
    }));
  }
  // Everything else (/api, QR images) goes straight to the network.
});
