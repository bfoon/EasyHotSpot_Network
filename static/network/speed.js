/* /speed/ — a phone or laptop measures its way to the box (Wi-Fi, routers, cables), then the internet the same way. */
(function () {
  "use strict";
  var NET = "https://speed.cloudflare.com/__down?bytes=";
  function $(id) { return document.getElementById(id); }
  function now() { return performance.now(); }
  function show(v, phase) {
    $("val").textContent = v == null ? "—" : (v >= 100 ? Math.round(v) : v.toFixed(1));
    $("ph").textContent = phase;
    var frac = Math.min(1, Math.log10(1 + (v || 0)) / 3);          // 0 … 1000 Mbps on a log scale
    $("arc").setAttribute("stroke-dasharray", (405 * frac).toFixed(1) + " 541");
  }
  function cell(id, v, unit) { $(id).innerHTML = (v == null ? "—" : (v >= 100 ? Math.round(v) : v.toFixed(1))) + " <small>" + unit + "</small>"; }

  function latency(n) {
    var times = [];
    function one(i) {
      if (i >= n) return Promise.resolve(times);
      var t = now();
      return fetch("/speed/ping/?r=" + Math.random(), {cache: "no-store"}).then(function (r) { return r.text(); })
        .then(function () { times.push(now() - t); return one(i + 1); });
    }
    return one(0).then(function (ts) {
      ts = ts.slice(2).sort(function (a, b) { return a - b; });            // the first two warm the connection
      var med = ts[Math.floor(ts.length / 2)], jit = 0;
      for (var i = 1; i < ts.length; i++) jit += Math.abs(ts[i] - ts[i - 1]);
      return {ms: med, jitter: ts.length > 1 ? jit / (ts.length - 1) : 0};
    });
  }

  function download(urlFor, seconds, streams, phase) {
    var total = 0, t0 = now(), stop = t0 + seconds * 1000, size = 1e6;
    function loop() {
      if (now() > stop) return Promise.resolve();
      var t = now(), n = size;
      return fetch(urlFor(n) + (urlFor(n).indexOf("?") > 0 ? "&" : "?") + "r=" + Math.random(), {cache: "no-store"}).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        var reader = r.body && r.body.getReader ? r.body.getReader() : null;
        if (!reader) return r.arrayBuffer().then(function (b) { total += b.byteLength; });
        function pump() {
          return reader.read().then(function (x) {
            if (x.done) return;
            total += x.value.length;
            show(total * 8 / ((now() - t0) / 1000) / 1e6, phase);
            if (now() > stop) { reader.cancel(); return; }
            return pump();
          });
        }
        return pump();
      }).then(function () {
        if (now() - t < 1500 && size < 50e6) size *= 2;
        return loop();
      });
    }
    var all = [];
    for (var i = 0; i < streams; i++) all.push(loop());
    return Promise.all(all).then(function () { return total * 8 / ((now() - t0) / 1000) / 1e6; });
  }

  function upload(seconds) {
    var piece = new Uint8Array(1 << 20);
    for (var o = 0; o < piece.length; o += 65536) crypto.getRandomValues(piece.subarray(o, o + 65536));
    var total = 0, t0 = now(), stop = t0 + seconds * 1000, mbs = 1;
    function loop() {
      if (now() > stop) return Promise.resolve();
      var parts = []; for (var i = 0; i < mbs; i++) parts.push(piece);
      var t = now();
      return fetch("/speed/up/", {method: "POST", body: new Blob(parts), headers: {"Content-Type": "application/octet-stream"}})
        .then(function (r) { return r.json(); }).then(function (d) {
          total += d.bytes || 0;
          show(total * 8 / ((now() - t0) / 1000) / 1e6, "upload");
          if (now() - t < 1200 && mbs < 16) mbs *= 2;
          return loop();
        });
    }
    return Promise.all([loop(), loop()]).then(function () { return total * 8 / ((now() - t0) / 1000) / 1e6; });
  }

  function f(v) { return v >= 100 ? String(Math.round(v)) : v.toFixed(1); }
  function verdict(r) {
    var v = $("verdict"), cls = "good", text;
    if (r.lan_down != null && r.lan_down < 5) {
      cls = "bad"; text = "<b>The Wi-Fi is the slow part.</b> Only " + f(r.lan_down) + " Mbps between this device and the network — come closer to the access point, away from walls, or try the other Wi-Fi band. The internet can't be faster than this.";
    } else if (r.lan_ms != null && r.lan_ms > 50) {
      cls = "mid"; text = "<b>The Wi-Fi is slow to answer</b> (" + Math.round(r.lan_ms) + " ms to the box). A weak signal or a crowded channel: calls and games suffer even when downloads look fine.";
    } else if (r.net_down == null) {
      cls = "mid"; text = "<b>The Wi-Fi is fine</b> (" + f(r.lan_down) + " Mbps to the box). The internet could not be tested — log in to the hotspot first, then test again.";
    } else if (r.net_down < 0.5 * r.lan_down) {
      cls = "mid"; text = "<b>The Wi-Fi is fine; the internet is the narrow part</b> (" + f(r.net_down) + " Mbps). That is your plan's speed, or the network's lines are busy right now.";
    } else {
      text = "<b>Both are fine.</b> " + f(r.lan_down) + " Mbps to the box and " + f(r.net_down) + " Mbps from the internet.";
    }
    v.className = "verdict show " + cls; v.innerHTML = text;
  }

  $("go").addEventListener("click", function () {
    var b = this, r = {};
    b.disabled = true; $("verdict").className = "verdict";
    show(null, "delay");
    latency(14).then(function (l) {
      r.lan_ms = l.ms; r.lan_jitter = l.jitter; cell("lanMs", l.ms, "ms"); cell("lanJit", l.jitter, "ms");
      return download(function (n) { return "/speed/blob/?bytes=" + n; }, 6, 3, "download");
    }).then(function (d) {
      r.lan_down = d; cell("lanDown", d, "Mbps");
      return upload(5);
    }).then(function (u) {
      r.lan_up = u; cell("lanUp", u, "Mbps");
      return download(function (n) { return NET + n; }, 6, 2, "internet").catch(function () { return null; });
    }).then(function (n) {
      r.net_down = n; cell("netDown", n, "Mbps");
      show(r.lan_down, "done");
      verdict(r);
      return fetch("/speed/result/", {method: "POST", body: JSON.stringify(r), headers: {"Content-Type": "application/json"}});
    }).catch(function (e) {
      $("verdict").className = "verdict show bad"; $("verdict").innerHTML = "<b>The test stopped</b> (" + (e && e.message || e) + "). Try again.";
    }).then(function () { b.disabled = false; b.innerHTML = '<i class="bi bi-arrow-repeat"></i> Test again'; });
  });
})();
