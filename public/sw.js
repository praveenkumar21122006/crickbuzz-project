/* Krikbuzz Live service worker: offline shell + last-known scorecard (PWA) */
const CACHE = 'krikbuzz-v2';
const PRECACHE = [
  '/', '/index.html', '/match.html', '/leaderboard.html',
  '/stats.html', '/insights.html', '/how-it-works.html', '/about.html', '/profile.html',
  '/styles.css', '/common.js', '/home.js', '/app.js', '/leaderboard.js',
  '/stats.js', '/insights.js', '/about.js', '/profile.js',
  '/manifest.webmanifest', '/icons/icon.svg'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(PRECACHE))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/ws')) return;
  if (url.pathname.startsWith('/api/auth/')) return;

  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirst(req, true));
    return;
  }
  event.respondWith(networkFirst(req, false));
});

async function networkFirst(req, isApi) {
  const cache = await caches.open(CACHE);
  try {
    const res = await fetch(req);
    if (res && res.ok) {
      const path = new URL(req.url).pathname;
      const cacheable = isApi || req.mode === 'navigate' || /\.(css|js|svg|webmanifest)$/.test(path);
      if (cacheable) cache.put(req, res.clone()).catch(() => {});
    }
    return res;
  } catch (err) {
    const url = new URL(req.url);
    let hit = await cache.match(req, { ignoreSearch: req.mode === 'navigate' });
    // Clean URLs (e.g. /stats) are cached as their .html file via navigation requests.
    if (!hit && req.mode === 'navigate' && !/\.[a-z0-9]+$/i.test(url.pathname)) {
      const clean = url.pathname.replace(/\/+$/, '') + '.html';
      hit = await cache.match(clean, { ignoreSearch: true });
    }
    // Offline API fallback: e.g. a balls request with a different `since`
    // still degrades to the last cached snapshot for that endpoint.
    if (!hit && url.pathname.startsWith('/api/')) {
      hit = await cache.match(req, { ignoreSearch: true });
    }
    if (hit) return hit;
    if (req.mode === 'navigate') {
      const fallback = (await cache.match('/index.html')) || (await cache.match('/'));
      if (fallback) return fallback;
    }
    if (url.pathname.startsWith('/api/')) {
      return new Response(JSON.stringify({ error: 'You are offline and no cached data is available.' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' }
      });
    }
    return new Response('Offline', { status: 503, headers: { 'Content-Type': 'text/plain' } });
  }
}
