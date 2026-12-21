"use strict";
// The browser persists this script, including the exact published document, as
// one service worker registration. No separate HTTP or CacheStorage entry is needed.
const documentCopy = FIELDWORK_DOCUMENT;
const headers = FIELDWORK_HEADERS;
const page = self.registration.scope;
self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.href === new URL("offline-ready", page).href) {
    event.respondWith(new Response(headers["X-EDSL-Fieldwork"], {headers: {"Cache-Control": "no-store"}}));
    return;
  }
  url.search = "";
  if (event.request.mode === "navigate" && url.href === page)
    event.respondWith(new Response(documentCopy, {headers}));
});
