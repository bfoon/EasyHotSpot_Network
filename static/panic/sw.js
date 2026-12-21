/* Community emergency app: keeps the app itself on the phone, so it opens (with the numbers to call) even far from
   the box. Alerts, voice notes and the API always come fresh from the box — never from this cache. */
var CACHE = "ehs-sos-v1";
var SHELL = ["/sos/", "/sos/manifest.webmanifest", "/static/panic/icon.svg"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});
self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});
self.addEventListener("fetch", function (e) {
  var u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.indexOf("/sos/api/") === 0 || u.pathname === "/sos/pulse") return;      // always live
  if (u.pathname === "/sos/" || u.pathname.indexOf("/static/") === 0 || u.pathname === "/sos/manifest.webmanifest") {
    e.respondWith(fetch(e.request).then(function (r) {                                      // fresh when the box answers
      if (r.ok) { var copy = r.clone(); caches.open(CACHE).then(function (c) { c.put(e.request, copy); }); }
      return r;
    }).catch(function () { return caches.match(e.request); }));
  }
});
self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window" }).then(function (list) {
    for (var i = 0; i < list.length; i++) if (list[i].url.indexOf("/sos/") >= 0) return list[i].focus();
    return self.clients.openWindow("/sos/");
  }));
});
