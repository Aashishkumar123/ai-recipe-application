// Recipe Chef service worker — rendered by pwa.views.service_worker
// Pages and list data: network first, last copy kept for offline. Static files: cache first
// (their URLs carry ?v= versions). POSTs, the recipe stream, login and admin are never cached.
const VERSION = "{{ version }}";
const STATIC_CACHE = `static-${VERSION}`;
const PAGES_CACHE  = `pages-${VERSION}`;
const DATA_CACHE   = `data-${VERSION}`;
const PRECACHE = {{ precache|safe }};
const OFFLINE_URL = "/offline/";
const MAX_STATIC_ENTRIES = 80;

self.addEventListener("install", (event) => {
    event.waitUntil(caches.open(STATIC_CACHE).then((cache) => cache.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
    event.waitUntil(
        caches.keys()
            .then((keys) => Promise.all(keys.filter((k) => !k.endsWith(VERSION)).map((k) => caches.delete(k))))
            .then(() => self.clients.claim())
    );
});

// Signed-out pages tell the worker to forget cached pages and list data (shared devices)
self.addEventListener("message", (event) => {
    if (event.data === "clear-user-data") {
        event.waitUntil(Promise.all([caches.delete(PAGES_CACHE), caches.delete(DATA_CACHE)]));
    }
});

async function trim(cacheName, max) {
    const cache = await caches.open(cacheName);
    const keys = await cache.keys();
    await Promise.all(keys.slice(0, Math.max(0, keys.length - max)).map((k) => cache.delete(k)));
}

async function cacheFirst(request) {
    const cached = await caches.match(request);
    if (cached) return cached;
    const response = await fetch(request);
    if (response.ok) {
        const cache = await caches.open(STATIC_CACHE);
        cache.put(request, response.clone()).then(() => trim(STATIC_CACHE, MAX_STATIC_ENTRIES));
    }
    return response;
}

async function networkFirst(request, cacheName, fallback) {
    try {
        const response = await fetch(request);
        if (response.ok && !response.redirected) {
            const cache = await caches.open(cacheName);
            cache.put(request, response.clone());
        }
        return response;
    } catch (err) {
        const cached = await caches.match(request, { cacheName });
        if (cached) return cached;
        if (fallback) return fallback();
        throw err;
    }
}

// Offline navigation: that page if we have it, else the chat page (sidebar lists work), else the offline page
async function offlinePage(request) {
    if (new URL(request.url).pathname === OFFLINE_URL) return caches.match(OFFLINE_URL);
    return (await caches.match(request.url.split("?")[0], { cacheName: PAGES_CACHE }))
        || (await caches.match("/chat/", { cacheName: PAGES_CACHE }))
        || (await caches.match(OFFLINE_URL));
}

self.addEventListener("fetch", (event) => {
    const { request } = event;
    if (request.method !== "GET") return;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;
    const path = url.pathname;
    if (path.startsWith("/admin") || path.startsWith("/auth/google") || path.startsWith("/auth/apple") || path === "/sw.js") return;

    if (path.startsWith("/static/")) {
        event.respondWith(cacheFirst(request));
    } else if (path === "/lists/api/" || path === "/lists/api/pantry/") {
        event.respondWith(networkFirst(request, DATA_CACHE));
    } else if (request.mode === "navigate") {
        event.respondWith(networkFirst(request, PAGES_CACHE, () => offlinePage(request)));
    }
});
