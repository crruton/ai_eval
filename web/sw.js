// Service worker: кеширует оболочку приложения, чтобы установленное PWA открывалось мгновенно.
// Данные API не кешируются никогда.
const CACHE = "aieval-shell-v3";
const SHELL = ["/app", "/static/style.css", "/static/theme.js", "/static/ui.js", "/static/i18n.js", "/static/en.js", "/static/app.js", "/static/icon.svg"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/v1/") || url.pathname.startsWith("/embed")) return;
  // сеть в приоритете, кеш — запасной вариант без связи
  e.respondWith(fetch(e.request).then((resp) => {
    if (resp.ok && (SHELL.includes(url.pathname) || url.pathname.startsWith("/static/"))) {
      const copy = resp.clone();
      caches.open(CACHE).then((c) => c.put(e.request, copy));
    }
    return resp;
  }).catch(() => caches.match(e.request).then((hit) => hit || caches.match("/app"))));
});
