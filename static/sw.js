/* Open Web Controller service worker.
 *
 * The controller is useless without the PC, so this is not an offline-first app. The worker exists to:
 *  - make the page installable,
 *  - keep pinned vendor files, fonts and icons in a cache (cache-first, they never change in place),
 *  - always prefer the network for pages and our own CSS/JS so an updated server is picked up at once,
 *  - show a friendly page when the PC can't be reached.
 *
 * Bump CACHE_VERSION whenever a precached file changes.
 */
const CACHE_VERSION = 'owc-v8';

const PRECACHE = [
    '/offline',
    '/manifest.json',
    '/static/css/tokens.css',
    '/static/css/style.css',
    '/static/css/pages.css',
    '/static/js/controller.js',
    '/static/vendor/socket.io.min.js',
    '/static/vendor/fonts/unbounded-latin.woff2',
    '/static/vendor/fonts/figtree-latin.woff2',
    '/static/vendor/fonts/jetbrains-mono-latin.woff2',
    '/static/icons/icon.svg',
    '/static/images/icon-192.png',
    '/static/images/icon-512.png',
    '/static/images/apple-touch-icon.png',
    '/static/media/keepawake.webm',
    '/static/media/keepawake.mp4',
];

// Never touched by the worker: live data and downloads.
const BYPASS = ['/socket.io', '/status', '/shutdown', '/lobby/qr-', '/setup/ca.pem'];
// Pinned files that are safe to serve straight from the cache.
const IMMUTABLE = ['/static/vendor/', '/static/images/', '/static/icons/', '/static/media/'];

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_VERSION)
            // Add one by one so a single missing file can't block the install.
            .then((cache) => Promise.all(PRECACHE.map((url) => cache.add(url).catch(() => null))))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys()
            .then((names) => Promise.all(
                names
                    .filter((name) => (name.startsWith('owc-') || name.startsWith('opencontroller-')) && name !== CACHE_VERSION)
                    .map((name) => caches.delete(name))
            ))
            .then(() => self.clients.claim())
    );
});

/** Our own CSS/JS: fresh from the network, cached copy only when the PC can't be reached. */
function networkFirst(request) {
    return fetch(request)
        .then((response) => {
            if (response.ok && response.type === 'basic') {
                const copy = response.clone();
                caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy)).catch(() => null);
            }
            return response;
        })
        .catch(() => caches.match(request, { ignoreSearch: true }).then((cached) => cached || Response.error()));
}

/**
 * Pages (controller, lobby, setup): always from the network. If the PC can't be reached, show the
 * offline page, never a cached controller: a controller that looks alive but talks to nothing is
 * worse than an honest message. The offline page is answered under the address that was asked for,
 * so it can return to exactly that page (a TV lobby stays a lobby) once the PC is back.
 */
function navigate(request) {
    return fetch(request).catch(() => caches.match('/offline', { ignoreSearch: true }).then((cached) => cached || Response.error()));
}

function cacheFirst(request) {
    return caches.match(request).then((cached) => cached || fetch(request).then((response) => {
        if (response.ok && response.type === 'basic') {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy)).catch(() => null);
        }
        return response;
    }));
}

self.addEventListener('fetch', (event) => {
    const request = event.request;
    if (request.method !== 'GET') return;

    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;
    if (BYPASS.some((prefix) => url.pathname.startsWith(prefix))) return;
    // Range requests (the keep-awake video) are simpler left to the browser.
    if (request.headers.has('range')) return;

    if (request.mode === 'navigate') {
        event.respondWith(navigate(request));
        return;
    }
    if (IMMUTABLE.some((prefix) => url.pathname.startsWith(prefix))) {
        event.respondWith(cacheFirst(request));
        return;
    }
    event.respondWith(networkFirst(request));
});

self.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
});
