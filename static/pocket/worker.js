/* The screens of the phone apps in a browser: they open without the box too. Pictures seen before stay for a while. */
const KEEP = 'pocket-1', SEEN = 'pocket-seen-1';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url); if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const pic = /^\/api\/v1\/files\/files\/[^/]+\/thumb$|^\/api\/v1\/pocket\/chat\/face\/\d+\/thumb$/.test(u.pathname), shell = /^\/(pocket\/(photos|files|chat|meet)\/$|static\/)/.test(u.pathname); if (!pic && !shell) return;
  e.respondWith((async () => { const c = await caches.open(pic ? SEEN : KEEP); if (pic) { const h = await c.match(e.request); if (h) return h; }
    try { const r = await fetch(e.request); if (r.ok && !r.redirected) { c.put(e.request, r.clone()); if (pic && Math.random() < .01) c.keys().then((k) => k.slice(0, Math.max(0, k.length - 3000)).forEach((x) => c.delete(x))); } return r; } catch (x) { const h = await c.match(e.request); if (h) return h; throw x; } })());
});
self.addEventListener('message', (e) => { if (e.data === 'forget') caches.delete(SEEN); });
