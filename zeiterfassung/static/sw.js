// Service Worker: hält nur die Programmoberfläche vor, niemals personenbezogene Daten.
const VERSION = "__VERSION__";   // setzt der Server beim Ausliefern ein
const CACHE = "kz-" + VERSION;
const SHELL = ["./", "style.css?v=" + VERSION, "app.js?v=" + VERSION, "manifest.webmanifest", "icons/icon.svg",
               "icons/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
  ).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return; // Daten nie cachen
  // Erst Netz, bei fehlender Verbindung die gespeicherte Oberfläche
  e.respondWith(
    fetch(e.request).then((resp) => {
      const copy = resp.clone();
      caches.open(CACHE).then((c) => c.put(e.request, copy));
      return resp;
    }).catch(() => caches.match(e.request).then((r) => r || caches.match("./")))
  );
});
