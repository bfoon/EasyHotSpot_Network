/* EasyHotSpot "Print near you" — places on a map, with or without the internet.
   PGeo.map(el, {me:[lat,lng]|null, pins:[{lat,lng,label,main}], onPick}) draws a street map (OpenStreetMap) when
   its pictures can be reached, otherwise a simple north-up sketch with distance rings.  No tracking, no keys. */
(function (g) {
  "use strict";
  var R = 6371000, rad = Math.PI / 180;
  function metres(a, b) { var dla = (b[0] - a[0]) * rad, dlo = (b[1] - a[1]) * rad, h = Math.pow(Math.sin(dla / 2), 2) + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.pow(Math.sin(dlo / 2), 2); return 2 * R * Math.asin(Math.min(1, Math.sqrt(h))); }
  function bearing(a, b) { var y = Math.sin((b[1] - a[1]) * rad) * Math.cos(b[0] * rad), x = Math.cos(a[0] * rad) * Math.sin(b[0] * rad) - Math.sin(a[0] * rad) * Math.cos(b[0] * rad) * Math.cos((b[1] - a[1]) * rad); return (Math.atan2(y, x) / rad + 360) % 360; }
  function nice(m) { if (m == null) return ""; return m < 950 ? Math.max(10, Math.round(m / 10) * 10) + " m" : (m / 1000).toFixed(m < 9500 ? 1 : 0) + " km"; }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }

  // tiles come through the box (no API key, cached, reachable before a customer has paid) — see apps/core/maptiles.py
  var TILES = "/maps/tiles/streets/{z}/{x}/{y}.png";
  var tilesOk = null, waiting = [];
  function tiles(cb) {                      // can this phone fetch map pictures right now? (asked once)
    if (tilesOk !== null) return cb(tilesOk);
    waiting.push(cb); if (waiting.length > 1) return;
    var img = new Image(), done = false, fin = function (ok) { if (done) return; done = true; tilesOk = ok; waiting.forEach(function (f) { f(ok); }); waiting = []; };
    img.onload = function () { fin(true); }; img.onerror = function () { fin(false); };
    setTimeout(function () { fin(false); }, 6000);   // first fetch goes box → upstream
    img.src = TILES.replace("{z}", "1").replace("{x}", "0").replace("{y}", "0");
  }
  function lib(cfg, cb) {
    if (g.L) return cb(true);
    var l = document.createElement("link"); l.rel = "stylesheet"; l.href = cfg.leafletCss; document.head.appendChild(l);
    var s = document.createElement("script"); s.src = cfg.leaflet; s.onload = function () { cb(!!g.L); }; s.onerror = function () { cb(false); }; document.head.appendChild(s);
  }

  function sketch(el, o) {                  // works with no internet at all
    var me = o.me, pins = (o.pins || []).filter(function (p) { return p.lat != null; });
    var c = me || (pins[0] ? [pins[0].lat, pins[0].lng] : null);
    if (!c) { el.innerHTML = '<div style="display:grid;place-items:center;height:100%;color:#6b6f68;font-size:.86rem;padding:10px;text-align:center">No place on the map yet</div>'; return; }
    var far = 60; pins.forEach(function (p) { far = Math.max(far, metres(c, [p.lat, p.lng])); });
    var W = 320, H = el.clientHeight > 190 ? 220 : 170, cx = W / 2, cy = H / 2, sc = (Math.min(W, H) / 2 - 26) / far;
    var step = [25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000].filter(function (s) { return far / s <= 3.2; })[0] || 100000;
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Map"><rect width="' + W + '" height="' + H + '" fill="#eef3ef"/>';
    for (var r = step; r * sc < Math.max(W, H); r += step) s += '<circle cx="' + cx + '" cy="' + cy + '" r="' + (r * sc).toFixed(1) + '" fill="none" stroke="#cfdcd3" stroke-dasharray="3 4"/><text x="' + (cx - r * sc * .71 - 3).toFixed(1) + '" y="' + (cy + r * sc * .71 + 9).toFixed(1) + '" font-size="9" fill="#8a958d" text-anchor="end">' + nice(r) + '</text>';
    s += '<text x="' + (W - 14) + '" y="16" font-size="11" font-weight="700" fill="#5d6a61" text-anchor="middle">N</text><path d="M' + (W - 14) + ' 20v12m-4-8l4-5 4 5" stroke="#5d6a61" fill="none" stroke-width="1.5"/>';
    pins.forEach(function (p) {
      var d = metres(c, [p.lat, p.lng]), b = bearing(c, [p.lat, p.lng]) * rad, x = cx + Math.sin(b) * d * sc, y = cy - Math.cos(b) * d * sc;
      if (me && p.main) s += '<line x1="' + cx + '" y1="' + cy + '" x2="' + x.toFixed(1) + '" y2="' + y.toFixed(1) + '" stroke="#f47230" stroke-width="2.5" stroke-dasharray="6 5" stroke-linecap="round"/>';
      s += '<g' + (o.onPick ? ' data-pin="' + esc(p.id || "") + '" style="cursor:pointer"' : "") + '><path d="M' + x.toFixed(1) + ' ' + y.toFixed(1) + 'c-9-12-11-15-11-20a11 11 0 0122 0c0 5-2 8-11 20z" fill="' + (p.main ? "#f47230" : "#1f4e79") + '" stroke="#fff" stroke-width="1.5"/><text x="' + x.toFixed(1) + '" y="' + (y - 16).toFixed(1) + '" font-size="10" text-anchor="middle">🖨</text>' +
        '<text x="' + x.toFixed(1) + '" y="' + (y + 12).toFixed(1) + '" font-size="10" font-weight="700" fill="#1b1f1c" text-anchor="middle" stroke="#eef3ef" stroke-width="3" paint-order="stroke">' + esc((p.label || "").slice(0, 22)) + '</text></g>';
    });
    if (me) s += '<circle cx="' + cx + '" cy="' + cy + '" r="13" fill="#1e88e5" opacity=".18"/><circle cx="' + cx + '" cy="' + cy + '" r="6" fill="#1e88e5" stroke="#fff" stroke-width="2"/><text x="' + cx + '" y="' + (cy + 20) + '" font-size="10" fill="#1565c0" font-weight="700" text-anchor="middle">' + esc(o.meLabel || "You") + '</text>';
    el.innerHTML = s + "</svg>";
    if (o.onPick) [].forEach.call(el.querySelectorAll("[data-pin]"), function (n) { n.addEventListener("click", function () { o.onPick(n.getAttribute("data-pin")); }); });
  }

  function street(el, o) {
    var L = g.L, pins = (o.pins || []).filter(function (p) { return p.lat != null; });
    if (el._map) { el._map.remove(); el._map = null; }
    el.innerHTML = "";
    var m = L.map(el, { zoomControl: !!o.edit, attributionControl: true, scrollWheelZoom: !!o.edit });
    el._map = m;
    m.attributionControl.setPrefix(false);   // no "Leaflet" link and its flag icon (page styles blew it up); map credits stay
    L.tileLayer(TILES, { maxZoom: 19, attribution: "© OpenStreetMap contributors" }).addTo(m);
    var pts = [];
    var icon = function (main) { return L.divIcon({ className: "", iconSize: [30, 38], iconAnchor: [15, 36], html: '<svg width="30" height="38" viewBox="0 0 30 38"><path d="M15 37C5 23 2 19 2 13a13 13 0 0126 0c0 6-3 10-13 24z" fill="' + (main ? "#f47230" : "#1f4e79") + '" stroke="#fff" stroke-width="2"/><text x="15" y="18" font-size="12" text-anchor="middle">🖨</text></svg>' }); };
    pins.forEach(function (p) {
      var mk = L.marker([p.lat, p.lng], { icon: icon(p.main), draggable: !!(o.edit && p.main) }).addTo(m);
      if (p.label) mk.bindTooltip(p.label, { permanent: pins.length < 6, direction: "bottom", offset: [0, 2] });
      if (o.onPick) mk.on("click", function () { o.onPick(p.id); });
      if (o.edit && p.main) mk.on("dragend", function () { var ll = mk.getLatLng(); o.onMove && o.onMove(ll.lat, ll.lng); });
      pts.push([p.lat, p.lng]);
    });
    if (o.me) {
      L.circleMarker(o.me, { radius: 7, color: "#fff", weight: 2, fillColor: "#1e88e5", fillOpacity: 1 }).addTo(m).bindTooltip(o.meLabel || "You", { direction: "top" });
      var main = pins.filter(function (p) { return p.main; })[0];
      if (main) L.polyline([o.me, [main.lat, main.lng]], { color: "#f47230", weight: 4, dashArray: "8 8" }).addTo(m);
      pts.push(o.me);
    }
    if (o.edit) m.on("click", function (e) { o.onMove && o.onMove(e.latlng.lat, e.latlng.lng); });
    if (pts.length > 1) m.fitBounds(pts, { padding: [34, 34], maxZoom: 18 }); else if (pts.length) m.setView(pts[0], 17); else m.setView(o.center || [13.45, -16.57], o.center ? 15 : 9);
    setTimeout(function () { m.invalidateSize(); }, 60);
  }

  function map(el, o) {
    if (!el) return;
    sketch(el, o);                           // at once; the street map replaces it when it can be loaded
    if (o.street === false) return;
    tiles(function (ok) { if (!ok) return; lib(g.EHS_PRINT || {}, function (ok2) { if (ok2 && el.isConnected) { try { street(el, o); } catch (e) { sketch(el, o); } } }); });
  }

  /* The phone's GPS.  Browsers only share it with secure pages; on a plain http page `can()` is false and the
     caller offers the helper page (https) instead, which sends the phone back here with #gps=lat,lng,accuracy. */
  function can() { return !!(g.isSecureContext && navigator.geolocation); }
  function locate(ok, fail) {
    if (!can()) return fail && fail("unavailable");
    navigator.geolocation.getCurrentPosition(function (p) { ok([p.coords.latitude, p.coords.longitude], p.coords.accuracy); },
      function (e) { fail && fail(e.code === 1 ? "denied" : "failed"); }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 20000 });
  }
  function watch(cb) { if (!can()) return null; return navigator.geolocation.watchPosition(function (p) { cb([p.coords.latitude, p.coords.longitude], p.coords.accuracy, p.coords.heading); }, function () {}, { enableHighAccuracy: true, maximumAge: 5000 }); }
  function fromHash() {
    var m = /[#&]gps=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?/.exec(location.hash || "");
    if (!m) return null;
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) {}
    return { at: [+m[1], +m[2]], acc: m[3] ? +m[3] : null };
  }
  function directions(lat, lng) { return "https://www.google.com/maps/dir/?api=1&destination=" + lat + "," + lng + "&travelmode=walking"; }

  g.PGeo = { metres: metres, bearing: bearing, nice: nice, esc: esc, map: map, sketch: sketch, can: can, locate: locate, watch: watch, fromHash: fromHash, directions: directions };
})(window);
