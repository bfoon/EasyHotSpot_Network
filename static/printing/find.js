/* EasyHotSpot "Print near you" — the customer's page.
   The file never leaves the phone until the shop enters the pickup code: it is kept in the browser (IndexedDB),
   pages are counted here (pdf.js), and only names and page counts go into the order. */
(function () {
  "use strict";
  var B = JSON.parse(document.getElementById("boot").textContent), G = window.PGeo, $ = function (id) { return document.getElementById(id); };
  var esc = G.esc, CUR = B.currency;
  var S = { files: [], colour: false, copies: 1, where: null, how: "", acc: null, shops: [], sort: "near", shop: null, pay: "cash", order: null, token: "", sending: false, anyColour: true };
  var money = function (v) { v = +v || 0; return CUR + " " + (v % 1 ? v.toFixed(2) : v.toLocaleString()); };
  function say(t) { var m = $("msg"); m.textContent = t || ""; m.hidden = !t; if (t) m.scrollIntoView({ block: "center", behavior: "smooth" }); }

  /* ---------- the files stay here: IndexedDB (memory when a browser forbids it) ---------- */
  var mem = {}, dbp = null;
  function db() {
    if (dbp) return dbp;
    dbp = new Promise(function (res) {
      try { var r = indexedDB.open("ehs-print", 1); r.onupgradeneeded = function () { r.result.createObjectStore("f"); }; r.onsuccess = function () { res(r.result); }; r.onerror = function () { res(null); }; } catch (e) { res(null); }
    });
    return dbp;
  }
  function put(key, blob) { mem[key] = blob; return db().then(function (d) { if (!d) return; return new Promise(function (res) { try { var t = d.transaction("f", "readwrite"); t.objectStore("f").put(blob, key); t.oncomplete = t.onerror = function () { res(); }; } catch (e) { res(); } }); }); }
  function get(key) { if (mem[key]) return Promise.resolve(mem[key]); return db().then(function (d) { if (!d) return null; return new Promise(function (res) { try { var q = d.transaction("f").objectStore("f").get(key); q.onsuccess = function () { res(q.result || null); }; q.onerror = function () { res(null); }; } catch (e) { res(null); } }); }); }
  function del(key) { delete mem[key]; return db().then(function (d) { if (!d) return; try { d.transaction("f", "readwrite").objectStore("f").delete(key); } catch (e) {} }); }
  function wipe() { mem = {}; return db().then(function (d) { if (!d) return; try { d.transaction("f", "readwrite").objectStore("f").clear(); } catch (e) {} }); }
  var store = { get: function (k) { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch (e) { return null; } }, set: function (k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} } };

  /* ---------- counting pages ---------- */
  var pdfReady = null;
  function pdfLib() {
    if (pdfReady) return pdfReady;
    pdfReady = new Promise(function (res) { var s = document.createElement("script"); s.src = window.EHS_PRINT.pdf; s.onload = function () { try { window.pdfjsLib.GlobalWorkerOptions.workerSrc = window.EHS_PRINT.worker; res(window.pdfjsLib); } catch (e) { res(null); } }; s.onerror = function () { res(null); }; document.head.appendChild(s); });
    return pdfReady;
  }
  function roughCount(buf) {                // when pdf.js can't run: read the page-tree count
    var t = new TextDecoder("latin1").decode(buf), m, best = 0, re = /\/Type\s*\/Pages\b[^>]*?\/Count\s+(\d+)/g;
    while ((m = re.exec(t))) best = Math.max(best, +m[1]);
    return best || (t.match(/\/Type\s*\/Page\b(?!s)/g) || []).length || 1;
  }
  function kindOf(name) { var e = (name.split(".").pop() || "").toLowerCase(); return e === "pdf" ? "pdf" : (e === "jpg" || e === "jpeg" || e === "png") ? "image" : e === "txt" ? "text" : ""; }
  function parseRanges(txt, total) { var set = {}; String(txt || "").replace(/\s/g, "").split(",").forEach(function (p) { var m = /^(\d+)(?:-(\d+))?$/.exec(p); if (!m) return; var a = +m[1], b = +(m[2] || m[1]); if (a > b) { var x = a; a = b; b = x; } for (var i = Math.max(1, a); i <= Math.min(b, total); i++) set[i] = 1; }); return Object.keys(set).map(Number).sort(function (a, b) { return a - b; }); }
  function toRanges(list) { var out = [], i = 0; while (i < list.length) { var a = list[i], b = a; while (i + 1 < list.length && list[i + 1] === b + 1) b = list[++i]; out.push(a === b ? "" + a : a + "-" + b); i++; } return out.join(","); }

  function addFiles(list) {
    say("");
    var jobs = [].map.call(list, function (file) {
      var kind = kindOf(file.name);
      if (!kind) { $("wordhint").hidden = false; say("“" + file.name + "” can't be printed as it is. PDF files and photos work."); return null; }
      if (file.size > B.max_mb * 1048576) { say("“" + file.name + "” is larger than " + B.max_mb + " MB."); return null; }
      if (S.files.length >= 8) { say("At most 8 files in one order."); return null; }
      var f = { key: "f" + Date.now() + Math.random().toString(36).slice(2, 7), name: file.name, kind: kind, total: 1, sel: null, size: file.size, counting: kind === "pdf" };
      S.files.push(f);
      return put(f.key, file).then(function () {
        if (kind !== "pdf") return;
        return file.arrayBuffer().then(function (buf) {
          return pdfLib().then(function (lib) {
            if (!lib) { f.total = roughCount(buf); f.counting = false; return; }
            return lib.getDocument({ data: buf.slice(0), isEvalSupported: false }).promise.then(function (doc) { f.total = doc.numPages; f.doc = doc; f.counting = false; }, function () { f.total = roughCount(buf); f.counting = false; });
          });
        });
      });
    }).filter(Boolean);
    drawFiles();
    Promise.all(jobs).then(function () { saveDraft(); drawFiles(); refresh(); });
  }
  function pagesOf(f) { return f.sel ? f.sel.length : f.total; }
  function totalPages() { return S.files.reduce(function (a, f) { return a + pagesOf(f); }, 0) * S.copies; }
  function saveDraft() { store.set("ehs-print-draft", { files: S.files.map(function (f) { return { key: f.key, name: f.name, kind: f.kind, total: f.total, sel: f.sel, size: f.size }; }), colour: S.colour, copies: S.copies }); }

  function drawFiles() {
    var box = $("files"); box.innerHTML = "";
    S.files.forEach(function (f, i) {
      var d = document.createElement("div"); d.className = "file";
      var choose = f.kind === "pdf" && f.total > 1 && !f.counting;
      d.innerHTML = '<div class="top"><span class="ic">' + (f.kind === "pdf" ? "📄" : f.kind === "image" ? "🖼" : "📝") + '</span><div class="nm"><b>' + esc(f.name) + '</b><span class="muted">' +
        (f.counting ? "Counting pages…" : pagesOf(f) + (f.sel ? " of " + f.total : "") + " page" + (pagesOf(f) === 1 ? "" : "s")) + '</span></div><button type="button" class="rm" aria-label="Remove">✕</button></div>' +
        (choose ? '<div class="pick"><button type="button" data-m="all" class="' + (f.sel ? "" : "on") + '">All ' + f.total + ' pages</button><button type="button" data-m="some" class="' + (f.sel ? "on" : "") + '">Choose pages</button></div>' : "") +
        (choose && f.sel ? '<input class="rng" inputmode="text" placeholder="e.g. 1-3,7" value="' + esc(toRanges(f.sel)) + '" aria-label="Pages to print"><div class="thumbs"></div>' : "");
      d.querySelector(".rm").onclick = function () { del(f.key); S.files.splice(i, 1); saveDraft(); drawFiles(); refresh(); };
      [].forEach.call(d.querySelectorAll(".pick button"), function (b) { b.onclick = function () { f.sel = b.dataset.m === "all" ? null : (f.sel || range(1, f.total)); saveDraft(); drawFiles(); refresh(); }; });
      var rng = d.querySelector(".rng");
      if (rng) {
        rng.onchange = function () { var l = parseRanges(rng.value, f.total); f.sel = l.length ? l : range(1, f.total); saveDraft(); drawFiles(); refresh(); };
        thumbs(d.querySelector(".thumbs"), f);
      }
      box.appendChild(d);
    });
    $("drop").classList.toggle("has", S.files.length > 0);
    $("drop").querySelector("b").textContent = S.files.length ? "Add another file" : "Choose a file or take a photo";
    $("s1").classList.toggle("done", S.files.length > 0);
  }
  function range(a, b) { var o = []; for (var i = a; i <= b; i++) o.push(i); return o; }
  function thumbs(el, f) {
    var n = Math.min(f.total, 60);
    for (var p = 1; p <= n; p++) (function (p) {
      var b = document.createElement("button"); b.type = "button"; b.className = "th" + (f.sel.indexOf(p) >= 0 ? " on" : ""); b.innerHTML = "<canvas></canvas><span>" + p + "</span>";
      b.onclick = function () { var i = f.sel.indexOf(p); if (i >= 0) { if (f.sel.length > 1) f.sel.splice(i, 1); } else { f.sel.push(p); f.sel.sort(function (a, b) { return a - b; }); } saveDraft(); b.classList.toggle("on", f.sel.indexOf(p) >= 0); var r = el.parentNode.querySelector(".rng"); if (r) r.value = toRanges(f.sel); el.parentNode.querySelector(".nm .muted").textContent = pagesOf(f) + " of " + f.total + " pages"; refresh(); };
      el.appendChild(b);
      if (f.doc && p <= 24) f.doc.getPage(p).then(function (pg) { var v = pg.getViewport({ scale: 1 }), s = 110 / v.width, vp = pg.getViewport({ scale: s }), c = b.querySelector("canvas"); c.width = vp.width; c.height = vp.height; pg.render({ canvasContext: c.getContext("2d"), viewport: vp }); }).catch(function () {});
    })(p);
    if (f.total > n) { var m = document.createElement("div"); m.className = "muted"; m.style.gridColumn = "1/-1"; m.textContent = "Pages " + (n + 1) + "–" + f.total + ": type them in the box above."; el.appendChild(m); }
  }

  /* ---------- step 2 and the shops ---------- */
  var tShops = null;
  function refresh() {
    var has = S.files.length > 0 && !S.files.some(function (f) { return f.counting; }), n = totalPages();
    $("s2").hidden = $("s3").hidden = !has;
    if (!has) return;
    $("copies").textContent = S.copies;
    $("sum").textContent = n + " page" + (n === 1 ? "" : "s") + " · " + (S.colour ? "colour" : "black & white") + (S.copies > 1 ? " · " + S.copies + " copies" : "");
    $("s2").classList.add("done");
    clearTimeout(tShops); tShops = setTimeout(loadShops, 150);
  }
  function loadShops() {
    var q = "pages=" + totalPages() + "&colour=" + (S.colour ? 1 : 0) + (S.where && S.how === "gps" ? "&lat=" + S.where[0] + "&lng=" + S.where[1] : "");
    fetch("/print/find/shops?" + q).then(function (r) { return r.json(); }).then(function (d) {
      S.shops = d.shops || []; S.anyColour = d.any_colour;
      if (S.how !== "gps") { S.where = d.where; S.how = d.how; }
      drawWhere(); drawShops();
      document.querySelector('[data-colour="1"]').disabled = !S.anyColour && !S.colour;
      $("colnote").textContent = S.anyColour ? "photos, logos" : "no colour printer nearby";
    }).catch(function () { $("shops").innerHTML = '<div class="err">Could not load the printers. Check that you are on the Wi-Fi.</div>'; });
  }
  function drawWhere() {
    var w = $("where"), h = "";
    if (S.how === "gps") h = '<span class="chip ok">📍 Using your location' + (S.acc ? " (±" + Math.round(S.acc) + " m)" : "") + "</span>";
    else {
      h = '<span class="chip">' + (S.where ? "📍 Distances from this Wi-Fi spot" : "Distance unknown") + "</span>";
      if (G.can()) h += '<button type="button" id="usegps">Use my GPS</button>';
      else if (B.gps_helper) h += '<a id="gpslink" href="' + esc(B.gps_helper) + (B.gps_helper.indexOf("?") < 0 ? "?" : "&") + "back=" + encodeURIComponent(location.origin + "/print/find/") + '">Use my GPS</a>';
    }
    w.innerHTML = h;
    var b = $("usegps"); if (b) b.onclick = askGps;
  }
  function askGps() {
    var b = $("usegps"); if (b) b.textContent = "Finding you…";
    G.locate(function (at, acc) { setGps(at, acc); }, function (why) { say(why === "denied" ? "Location is switched off for this page. Distances are shown from this Wi-Fi spot instead." : "Could not find your location. Distances are shown from this Wi-Fi spot."); drawWhere(); });
  }
  function setGps(at, acc) { S.where = at; S.how = "gps"; S.acc = acc; store.set("ehs-print-gps", { at: at, acc: acc, t: Date.now() }); say(""); loadShops(); if (S.order) drawWay(); }
  function drawShops() {
    var box = $("shops"), list = S.shops.slice();
    if (!list.length) { box.innerHTML = '<div class="muted">' + (S.colour ? "No colour printer is available right now — try black &amp; white." : "No printer is available right now.") + "</div>"; $("sort").hidden = true; return; }
    if (S.sort === "cheap") list.sort(function (a, b) { return (b.open - a.open) || (a.total - b.total) || ((a.distance == null ? 1e12 : a.distance) - (b.distance == null ? 1e12 : b.distance)); });
    $("sort").hidden = list.length < 2 || list.every(function (s) { return s.distance == null; });
    box.innerHTML = "";
    list.forEach(function (s) {
      var b = document.createElement("button"); b.type = "button"; b.className = "shop" + (s.open ? "" : " closed");
      var tags = (s.open ? "" : '<span class="tag off">Closed now</span>') + (s.tags.indexOf("closest") >= 0 ? '<span class="tag near">Closest</span>' : "") + (s.tags.indexOf("cheapest") >= 0 ? '<span class="tag cheap">Cheapest</span>' : "") +
        (s.discount ? '<span class="tag disc">−' + s.discount_pct + "%</span>" : (s.discount_from ? '<span class="tag disc">−' + s.discount_offer + "% from " + s.discount_from + " pages</span>" : ""));
      b.innerHTML = '<div><div class="nm">' + esc(s.name) + "</div><div>" + tags + '</div></div><div class="pr">' + (s.discount ? "<s>" + money(s.total + s.discount) + "</s>" : "") + money(s.total) + "</div>" +
        '<div class="meta">' + (s.distance != null ? "🚶 " + G.nice(s.distance) + " · about " + s.walk_min + " min" : esc(s.landmark || "")) + (s.distance != null && s.landmark ? "<br>" + esc(s.landmark) : "") + '</div><div class="each">' + money(s.unit) + " a page</div>";
      b.onclick = function () { if (!s.open) return say(s.name + " is closed right now."); openShop(s); };
      box.appendChild(b);
    });
  }

  /* ---------- one shop: map, price, pay ---------- */
  function openShop(s) {
    S.shop = s; say("");
    $("shname").textContent = s.name;
    $("shmeta").innerHTML = [s.distance != null ? "🚶 " + G.nice(s.distance) + " · about " + s.walk_min + " min walk" : "", esc(s.landmark), esc(s.hours)].filter(Boolean).join(" · ");
    var n = totalPages();
    $("bill").innerHTML = '<div class="row"><span>' + n + " page" + (n === 1 ? "" : "s") + " × " + money(s.unit) + (S.colour ? " (colour)" : " (black & white)") + "</span><span>" + money(s.total + s.discount) + "</span></div>" +
      (s.discount ? '<div class="row less"><span>Discount ' + s.discount_pct + "% (" + s.discount_from + "+ pages)</span><span>− " + money(s.discount) + "</span></div>" : "") + '<div class="row tot"><span>To pay</span><span>' + money(s.total) + "</span></div>";
    $("paywave").hidden = !B.wave; if (!B.wave) S.pay = "cash";
    paint("pay", S.pay);
    $("order").textContent = "Order · " + money(s.total); $("order").disabled = false;
    $("sheet").hidden = false; document.body.style.overflow = "hidden";
    G.map($("map"), { me: S.where, meLabel: S.how === "gps" ? "You" : "This Wi-Fi", pins: [{ lat: s.lat, lng: s.lng, label: s.name, main: true }], street: B.street_map !== false || undefined });
  }
  function closeSheet() { $("sheet").hidden = true; document.body.style.overflow = ""; }
  function paint(attr, val) { [].forEach.call(document.querySelectorAll("[data-" + attr + "]"), function (b) { b.classList.toggle("on", b.dataset[attr] === String(val)); }); }

  function placeOrder() {
    var b = $("order"); b.disabled = true; b.textContent = "Ordering…";
    var body = { shop: S.shop.id, colour: S.colour, copies: S.copies, pay: S.pay, files: S.files.map(function (f) { return { name: f.name, total: f.total, ranges: f.sel ? toRanges(f.sel) : "" }; }) };
    if (S.where && S.how === "gps") { body.lat = S.where[0]; body.lng = S.where[1]; }
    fetch("/print/find/order", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(function (r) { return r.json().then(function (d) { return [r.ok, d]; }); }).then(function (x) {
      if (!x[0]) { b.disabled = false; b.textContent = "Order · " + money(S.shop.total); closeSheet(); return say(x[1].error || "Could not order."); }
      S.order = x[1].order; S.token = x[1].token;
      store.set("ehs-print-order", { ref: S.order.ref, token: S.token, keys: S.files.map(function (f) { return f.key; }) });
      store.set("ehs-print-draft", null);
      closeSheet(); showTicket();
      if (S.order.checkout) location.href = S.order.checkout;
    }).catch(function () { b.disabled = false; b.textContent = "Order · " + money(S.shop.total); say("No answer from the Wi-Fi. Try again."); });
  }

  /* ---------- the ticket ---------- */
  var poll = null, watchId = null, keys = [];
  function showTicket() {
    $("build").hidden = true; $("ticket").hidden = false; window.scrollTo(0, 0);
    keys = (store.get("ehs-print-order") || {}).keys || [];
    drawTicket(); drawWay();
    clearInterval(poll); poll = setInterval(tick, 3000);
    if (watchId == null && S.how === "gps") watchId = G.watch(function (at, acc) { S.where = at; S.acc = acc; drawWay(true); });
  }
  var LABEL = {
    unpaid: ["Pay with Wave to get your code working", "The shop is only paid when you have your pages."],
    ready: ["Go to the shop and show this code", "Nothing prints until they enter it."],
    called: ["Sending your file to the printer…", "Keep this page open."],
    printing: ["Printing…", "Your pages are coming out."],
    done: ["🎉 Done — collect your pages", ""],
    cancelled: ["Order cancelled", ""], expired: ["This order was never collected", ""], failed: ["The printer could not print it", "Ask the shop to try again with the same code."]
  };
  function drawTicket() {
    var o = S.order, l = LABEL[o.state] || [o.state_label, ""];
    $("tstate").innerHTML = esc(l[0]) + "<small>" + esc(o.note || l[1]) + (o.money === "refunded" ? " Your Wave payment was given back." : o.money === "refund_due" ? " Your Wave payment will be given back." : "") + "</small>";
    $("codebox").hidden = !o.code; $("code").textContent = (o.code || "").replace(/(\d{3})(\d{3})/, "$1 $2");
    $("codehint").textContent = o.pay === "cash" ? "Pay " + money(o.price) + " cash at " + o.shop : (o.state === "unpaid" ? "Works after the Wave payment" : "Paid with Wave ✓");
    var wb = $("wavebtn"); wb.hidden = !(o.state === "unpaid" && o.checkout); if (o.checkout) wb.href = o.checkout;
    if (o.state === "unpaid" && o.instructions) $("tstate").querySelector("small").textContent = o.instructions;
    var order = ["ready", "called", "printing", "done"], at = order.indexOf(o.state === "unpaid" ? "ready" : o.state);
    [].forEach.call($("steps").children, function (li, i) { li.classList.toggle("on", at >= 0 && i <= at && o.state !== "unpaid"); li.classList.toggle("now", i === at && o.state !== "done"); });
    $("steps").hidden = at < 0;
    var open = ["unpaid", "ready", "called", "printing"].indexOf(o.state) >= 0;
    $("tsum").textContent = o.pages + " page" + (o.pages === 1 ? "" : "s") + " · " + (o.colour ? "colour" : "black & white") + (o.copies > 1 ? " · " + o.copies + " copies" : "");
    $("tprice").textContent = money(o.price);
    $("tfiles").innerHTML = o.files.map(function (f) { return '<div class="fl"><span>' + esc(f.name) + (f.ranges ? " · pages " + esc(f.ranges) : "") + "</span><span>" + (f.sent ? "✓ sent" : f.pages + " p") + "</span></div>"; }).join("");
    $("cancel").hidden = !(o.state === "unpaid" || o.state === "ready");
    $("keep").hidden = !open; $("waycard").hidden = !open && o.state !== "failed";
    $("again").hidden = open; $("backbtn").hidden = open || !B.back; if (B.back) $("backbtn").href = B.back;
    if (!open) { clearInterval(poll); poll = null; if (o.state !== "failed") { wipe(); store.set("ehs-print-order", null); } else poll = setInterval(tick, 5000); }
  }
  function drawWay(light) {
    var o = S.order; if (!o) return;
    $("wshop").textContent = o.shop; $("wmeta").textContent = [o.landmark, o.hours].filter(Boolean).join(" · ");
    var has = o.lat != null, d = has && S.where ? G.metres(S.where, [o.lat, o.lng]) : null;
    $("wdist").textContent = d != null ? G.nice(d) : ""; $("wwalk").textContent = d != null ? (d < 25 ? "You are there — show your code" : "about " + Math.max(1, Math.round(d / 75)) + " min walk" + (S.how === "gps" ? "" : " from this Wi-Fi spot")) : (has ? "" : "Ask for " + o.shop);
    $("direct").hidden = !has; if (has) $("direct").href = G.directions(o.lat, o.lng);
    var c = $("compass"); c.hidden = !(d != null && S.how === "gps");
    if (!c.hidden) { c.dataset.bearing = G.bearing(S.where, [o.lat, o.lng]); turn(); }
    $("map2").hidden = !has;
    if (has && !light) G.map($("map2"), { me: S.where, meLabel: S.how === "gps" ? "You" : "This Wi-Fi", pins: [{ lat: o.lat, lng: o.lng, label: o.shop, main: true }], street: B.street_map !== false || undefined });
  }
  var heading = null;
  function turn() { var c = $("compass"), b = +c.dataset.bearing || 0; $("arrow").style.transform = "rotate(" + (b - (heading || 0) - 90) + "deg)"; }
  window.addEventListener("deviceorientationabsolute", function (e) { if (e.alpha != null) { heading = 360 - e.alpha; turn(); } });
  window.addEventListener("deviceorientation", function (e) { if (e.webkitCompassHeading != null) { heading = e.webkitCompassHeading; turn(); } });

  function tick() {
    if (!S.order || S.sending) return;
    fetch("/print/find/o/" + S.order.ref + "/", { headers: { "X-Order-Token": S.token } }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d) return;
      var was = S.order.state; S.order = d.order;
      if (was !== d.order.state) { drawTicket(); if (d.order.state === "called" && navigator.vibrate) navigator.vibrate([120, 60, 120]); }
      if ((d.order.state === "called" || d.order.state === "printing") && d.order.files.some(function (f) { return !f.sent; })) sendFiles();
    }).catch(function () {});
  }
  function sendFiles() {
    if (S.sending) return; S.sending = true;
    var o = S.order, todo = o.files.map(function (f, i) { return i; }).filter(function (i) { return !o.files[i].sent; });
    $("prog").hidden = false;
    (function next() {
      if (!todo.length) { S.sending = false; $("prog").hidden = true; $("reattach").hidden = true; return tick(); }
      var i = todo.shift();
      get(keys[i]).then(function (blob) {
        if (!blob) { S.sending = false; $("prog").hidden = true; $("reattach").hidden = false; say("This phone no longer has “" + o.files[i].name + "”. Choose it again."); return; }
        var fd = new FormData(); fd.append("file", blob, o.files[i].name);
        var x = new XMLHttpRequest(); x.open("POST", "/print/find/o/" + o.ref + "/file/" + i + "/"); x.setRequestHeader("X-Order-Token", S.token);
        $("progt").textContent = "Sending " + o.files[i].name + "…";
        x.upload.onprogress = function (e) { if (e.lengthComputable) $("bar").style.width = Math.round(e.loaded / e.total * 100) + "%"; };
        x.onload = function () {
          var d = {}; try { d = JSON.parse(x.responseText); } catch (e) {}
          if (x.status === 200 && d.order) { S.order = d.order; drawTicket(); $("bar").style.width = "0"; del(keys[i]); return next(); }
          S.sending = false; $("prog").hidden = true; say(d.error || "The file could not be sent. Stay close to the Wi-Fi and wait a moment.");
        };
        x.onerror = function () { S.sending = false; $("prog").hidden = true; say("The Wi-Fi dropped while sending. It will try again."); };
        x.send(fd);
      });
    })();
  }

  /* ---------- wiring ---------- */
  $("pick").onchange = function (e) { addFiles(e.target.files); e.target.value = ""; };
  var drop = $("drop");
  ["dragover", "dragenter"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); }); });
  drop.addEventListener("drop", function (e) { e.preventDefault(); if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files); });
  [].forEach.call(document.querySelectorAll("[data-colour]"), function (b) { b.onclick = function () { S.colour = b.dataset.colour === "1"; paint("colour", b.dataset.colour); saveDraft(); refresh(); }; });
  [].forEach.call(document.querySelectorAll("[data-pay]"), function (b) { b.onclick = function () { S.pay = b.dataset.pay; paint("pay", S.pay); }; });
  [].forEach.call(document.querySelectorAll("[data-sort]"), function (b) { b.onclick = function () { S.sort = b.dataset.sort; paint("sort", S.sort); drawShops(); }; });
  $("cminus").onclick = function () { S.copies = Math.max(1, S.copies - 1); saveDraft(); refresh(); };
  $("cplus").onclick = function () { S.copies = Math.min(50, S.copies + 1); saveDraft(); refresh(); };
  $("sheetx").onclick = closeSheet; $("sheet").addEventListener("click", function (e) { if (e.target === $("sheet")) closeSheet(); });
  $("order").onclick = placeOrder;
  $("cancel").onclick = function () { if (!confirm("Cancel this order?")) return; fetch("/print/find/o/" + S.order.ref + "/cancel", { method: "POST", headers: { "X-Order-Token": S.token } }).then(function (r) { return r.json(); }).then(function (d) { if (d.order) { S.order = d.order; drawTicket(); } else say(d.error); }); };
  $("again").onclick = function () { var keepShop = S.order && S.order.shop_id; S.order = null; S.files = []; wipe(); store.set("ehs-print-order", null); $("ticket").hidden = true; $("build").hidden = false; drawFiles(); refresh(); say(""); window.scrollTo(0, 0); S.prefer = keepShop; };
  $("repick").onchange = function (e) { [].forEach.call(e.target.files, function (file) { S.order.files.forEach(function (f, i) { if (f.name === file.name || S.order.files.length === 1) { keys[i] = keys[i] || "r" + i; put(keys[i], file); } }); }); $("reattach").hidden = true; say(""); setTimeout(tick, 300); };

  /* ---------- start: GPS from the helper, an order in progress, a draft ---------- */
  var h = G.fromHash(), saved = store.get("ehs-print-gps");
  if (h) { S.where = h.at; S.how = "gps"; S.acc = h.acc; store.set("ehs-print-gps", { at: h.at, acc: h.acc, t: Date.now() }); }
  else if (saved && Date.now() - saved.t < 20 * 60000) { S.where = saved.at; S.how = "gps"; S.acc = saved.acc; }
  var qs = new URLSearchParams(location.search), cur = store.get("ehs-print-order");
  if (qs.get("o") && qs.get("t")) cur = { ref: qs.get("o"), token: qs.get("t"), keys: (cur && cur.ref === qs.get("o") ? cur.keys : []) };
  function startBuild() {
    var d = store.get("ehs-print-draft");
    if (d && d.files && d.files.length) {
      S.colour = !!d.colour; S.copies = d.copies || 1; paint("colour", S.colour ? "1" : "0");
      Promise.all(d.files.map(function (f) { return get(f.key).then(function (b) { return b ? f : null; }); })).then(function (l) { S.files = l.filter(Boolean); drawFiles(); refresh(); });
    }
    if (S.how !== "gps" && G.can() && navigator.permissions) navigator.permissions.query({ name: "geolocation" }).then(function (p) { if (p.state === "granted") askGps(); }).catch(function () {});
  }
  if (cur && cur.ref) {
    fetch("/print/find/o/" + cur.ref + "/", { headers: { "X-Order-Token": cur.token } }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d) { store.set("ehs-print-order", null); return startBuild(); }
      S.order = d.order; S.token = cur.token; store.set("ehs-print-order", cur);
      try { history.replaceState(null, "", location.pathname); } catch (e) {}
      showTicket(); tick();
    }).catch(startBuild);
  } else startBuild();
})();
