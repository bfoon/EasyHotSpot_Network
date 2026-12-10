/* EasyHotSpot "Print near you" — the provider's desk: orders on their way, type the code, print. */
(function () {
  "use strict";
  var B = JSON.parse(document.getElementById("boot").textContent), $ = function (id) { return document.getElementById(id); };
  var KEY = "ehs-desk-" + B.token.slice(0, 8), key = null, known = {}, first = true, ctx = null, found = null;
  try { key = localStorage.getItem(KEY); } catch (e) {}
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  var money = function (v) { v = +v || 0; return B.currency + " " + (v % 1 ? v.toFixed(2) : v.toLocaleString()); };
  function say(t) { var m = $("msg"); m.textContent = t || ""; m.hidden = !t; }
  function api(op, body) {
    return fetch("/print/desk/" + B.token + "/" + op, { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Key": key || "" }, body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json().then(function (d) { if (r.status === 401) { lock(); } return [r.ok, d]; }); });
  }
  function lock() { key = null; try { localStorage.removeItem(KEY); } catch (e) {} $("desk").hidden = true; $("gate").hidden = false; $("pin").focus(); }
  function beep() { try { ctx = ctx || new (window.AudioContext || window.webkitAudioContext)(); [0, .18, .36].forEach(function (t, i) { var o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = [880, 1175, 1568][i]; o.connect(g); g.connect(ctx.destination); g.gain.setValueAtTime(.25, ctx.currentTime + t); g.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + t + .16); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + .17); }); } catch (e) {} if (navigator.vibrate) navigator.vibrate([150, 80, 150]); }
  function note(o) { try { if (window.Notification && Notification.permission === "granted") new Notification("New print order", { body: o.pages + " page(s) · " + money(o.price) + " · " + (o.pay === "wave" ? "paid by Wave" : "cash") }); } catch (e) {} }
  function what(o) { return o.pages + " page" + (o.pages === 1 ? "" : "s") + " · " + (o.colour ? "colour" : "black & white") + (o.copies > 1 ? " · " + o.copies + " copies" : ""); }
  function payTag(o) { return o.pay === "wave" ? '<span class="paytag wave">' + (o.state === "unpaid" ? "Wave — paying…" : "Paid by Wave") + "</span>" : '<span class="paytag cash">Cash ' + money(o.price) + "</span>"; }
  var STATE = { unpaid: "Paying with Wave…", ready: "On the way", called: "Waiting for the customer's phone…", printing: "Printing…" };

  function draw(d) {
    var box = $("orders"); $("count").textContent = d.orders.length ? "(" + d.orders.length + ")" : "";
    box.innerHTML = d.orders.length ? "" : '<div class="muted">No orders yet. New ones appear here by themselves, with a sound.</div>';
    d.orders.forEach(function (o) {
      if (!known[o.ref] && !first) { beep(); note(o); }
      known[o.ref] = 1;
      var el = document.createElement("div"); el.className = "ord" + (o.state === "called" || o.state === "printing" ? " hot" : "");
      el.innerHTML = '<div class="h"><span>' + esc(what(o)) + "</span><span>" + money(o.price) + '</span></div><div class="m">' + payTag(o) + " " + esc(STATE[o.state] || o.state_label) + (o.distance != null && o.state === "ready" ? " · ordered " + (o.distance < 950 ? o.distance + " m" : (o.distance / 1000).toFixed(1) + " km") + " away" : "") + "</div>" +
        (o.note ? '<div class="m" style="color:#b3430b">' + esc(o.note) + "</div>" : "") +
        (o.state === "called" ? '<div class="acts"><button class="btn alt" data-a="back">Not here yet</button></div>' : "") +
        (o.state === "printing" ? '<div class="m">' + o.files.map(function (f) { return esc(f.name); }).join(", ") + "</div>" : "");
      [].forEach.call(el.querySelectorAll("[data-a]"), function (b) { b.onclick = function () { api(b.dataset.a, { ref: o.ref }).then(load); }; });
      box.appendChild(el);
    });
    first = false;
    var t = d.today;
    $("today").innerHTML = "<div><b>" + t.prints + "</b><small>prints</small></div><div><b>" + t.pages + "</b><small>pages</small></div><div><b>" + money(t.cash + t.wave) + "</b><small>earned</small></div>";
    $("fees").textContent = (t.wave ? "Wave prints: " + money(t.wave) + " comes to your Wave. " : "") + (t.fees ? "Hosting fee on today's cash prints: " + money(t.fees) + "." : "");
    var sh = $("shops"); if (!sh.dataset.editing) {
      sh.innerHTML = "";
      d.shops.forEach(function (s) {
        var ok = s.printer === "idle" || s.printer === "processing", el = document.createElement("div");
        el.innerHTML = '<div class="sw-row"><div><b>' + esc(s.name) + '</b><div class="muted"><span class="dotp ' + (ok ? "idle" : s.printer === "unknown" || s.printer === "none" ? "unk" : "bad") + '"></span>' + (ok ? "Printer ready" : esc(s.message || "Printer: " + s.printer)) + '</div></div><div style="text-align:right"><button type="button" class="tog' + (s.open ? " on" : "") + '" aria-label="Open or closed"></button><div class="muted">' + (s.open ? "Open" : "Closed") + "</div></div></div>" +
          '<details><summary class="muted">My prices</summary><div class="prices"><div><label>Black &amp; white, a page</label><input data-k="price_bw" inputmode="decimal" value="' + s.price_bw + '"></div>' + (s.colour ? '<div><label>Colour, a page</label><input data-k="price_colour" inputmode="decimal" value="' + s.price_colour + '"></div>' : "<div></div>") +
          '<div><label>Discount from (pages)</label><input data-k="discount_from" inputmode="numeric" value="' + s.discount_from + '"></div><div><label>Discount %</label><input data-k="discount_pct" inputmode="numeric" value="' + s.discount_pct + '"></div></div><button type="button" class="btn alt" data-save>Save prices</button></details>';
        el.querySelector(".tog").onclick = function () { api("shop", { shop: s.id, open: !s.open }).then(function (x) { if (x[0]) draw(x[1]); }); };
        el.querySelector("details").addEventListener("toggle", function (e) { if (e.target.open) sh.dataset.editing = "1"; else delete sh.dataset.editing; });
        el.querySelector("[data-save]").onclick = function () { var b = { shop: s.id }; [].forEach.call(el.querySelectorAll("[data-k]"), function (i) { b[i.dataset.k] = i.value; }); delete sh.dataset.editing; api("shop", b).then(function (x) { if (x[0]) { say(""); draw(x[1]); } else say(x[1].error); }); };
        sh.appendChild(el);
      });
    }
    $("recentc").hidden = !d.recent.length;
    $("recent").innerHTML = d.recent.map(function (o) { return '<div class="fl"><span>' + esc(what(o)) + " · " + esc(o.state_label) + (o.state === "failed" ? ' <a href="#" data-retry="' + o.ref + '">try again</a>' : "") + "</span><span>" + money(o.price) + "</span></div>"; }).join("");
    [].forEach.call(document.querySelectorAll("[data-retry]"), function (a) { a.onclick = function (e) { e.preventDefault(); api("retry", { ref: a.dataset.retry }).then(function (x) { say(x[0] ? "" : x[1].error); load(); }); }; });
    if (found) { var cur = d.orders.concat(d.recent).filter(function (o) { return o.ref === found.ref; })[0]; if (cur) { found = cur; drawFound(); } }
  }
  function drawFound() {
    var o = found, f = $("found"); if (!o) { f.innerHTML = ""; return; }
    var h = '<div class="found"><div class="big">' + esc(what(o)) + "</div><div>" + o.files.map(function (x) { return esc(x.name) + (x.ranges ? " (pages " + esc(x.ranges) + ")" : ""); }).join("<br>") + '</div><div style="margin:8px 0">' + payTag(o) + "</div>";
    if (o.state === "unpaid") h += '<div class="muted">The Wave payment has not arrived yet. Ask the customer to finish paying.</div>';
    else if (o.state === "ready") h += (o.pay === "cash" ? '<div class="big" style="color:#0b6a3d">Take ' + money(o.price) + ' cash</div><button type="button" class="btn acc" id="go">I have the cash — print</button>' : '<div class="muted">Already paid with Wave. You are paid when it has printed.</div><button type="button" class="btn acc" id="go">Print now</button>') + '<button type="button" class="btn alt" id="clr">Not this one</button>';
    else if (o.state === "called") h += '<div class="big">📲 Asking the customer\'s phone for the file…</div><div class="muted">Their print page must be open. It starts by itself.</div>';
    else if (o.state === "printing") h += '<div class="big">🖨 Printing…</div>';
    else if (o.state === "done") h += '<div class="big" style="color:#0b6a3d">✓ Done — hand over the pages</div><button type="button" class="btn alt" id="clr">Next customer</button>';
    else h += '<div class="big" style="color:#a00d1f">' + esc(o.state_label) + '</div><div class="muted">' + esc(o.note || "") + "</div>" + (o.state === "failed" ? '<button type="button" class="btn acc" id="retry">Try again</button>' : "") + '<button type="button" class="btn alt" id="clr">Close</button>';
    f.innerHTML = h + "</div>";
    var go = $("go"); if (go) go.onclick = function () { go.disabled = true; api("go", { ref: o.ref }).then(function (x) { if (x[0]) { found = x[1].order; drawFound(); load(); } else { say(x[1].error); go.disabled = false; } }); };
    var c = $("clr"); if (c) c.onclick = function () { found = null; $("code").value = ""; drawFound(); $("code").focus(); };
    var r = $("retry"); if (r) r.onclick = function () { api("retry", { ref: o.ref }).then(function (x) { if (x[0]) { found = x[1].order; drawFound(); } else say(x[1].error); }); };
  }
  function load() { return api("live").then(function (x) { if (x[0]) draw(x[1]); }).catch(function () {}); }
  function open() { $("gate").hidden = true; $("desk").hidden = false; load(); setInterval(load, 4000); $("code").focus(); }

  $("code").addEventListener("input", function () {
    var v = this.value.replace(/\D/g, "").slice(0, 6); this.value = v.length > 3 ? v.slice(0, 3) + " " + v.slice(3) : v;
    if (v.length === 6) { say(""); api("code", { code: v }).then(function (x) { if (x[0]) { found = x[1].order; drawFound(); } else { found = null; drawFound(); say(x[1].error); } }); }
  });
  $("pingo").onclick = function () { api("pin", { pin: $("pin").value.trim() }).then(function (x) { if (x[0]) { key = x[1].key; try { localStorage.setItem(KEY, key); } catch (e) {} say(""); open(); } else say(x[1].error); }); };
  $("pin").addEventListener("keydown", function (e) { if (e.key === "Enter") $("pingo").click(); });
  $("sound").onclick = function (e) { e.preventDefault(); beep(); if (window.Notification && Notification.permission === "default") Notification.requestPermission(); this.textContent = "Sound is on"; };
  $("out").onclick = function (e) { e.preventDefault(); lock(); };
  if (key) api("live").then(function (x) { if (x[0]) { $("gate").hidden = true; $("desk").hidden = false; draw(x[1]); setInterval(load, 4000); } }); else lock();
})();
