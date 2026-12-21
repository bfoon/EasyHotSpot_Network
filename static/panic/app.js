/* Community emergency app (/sos/): the panic button, the alarm, voice notes to everyone.
   Works on the box's Wi-Fi only, without internet. Phones ask the tiny /sos/pulse every 3 s (nginx answers it from a
   file); only when it changed do they fetch their feed. Written for old phones too: no ?. or ?? here. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var LS = {
    get: function (k, d) { try { var v = localStorage.getItem("sos:" + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: function (k, v) { try { localStorage.setItem("sos:" + k, JSON.stringify(v)); } catch (e) { /* private mode */ } }
  };
  var SECURE = !!window.isSecureContext;
  var S = {
    token: LS.get("token", ""), info: LS.get("info", null), feed: null, v: 0, fails: 0, lastHello: 0,
    seen: LS.get("seen", []), heard: LS.get("heard", []), pos: null, heading: null, open: null, muted: false,
    myAlert: null, recAlert: null, armed: false, busy: false
  };
  var KINDS = { help: "Help needed", medical: "Medical emergency", fire: "Fire", danger: "Danger / violence", flood: "Flood or storm",
    lost: "Lost person", other: "Other emergency", official: "Official alert", checkin: "Are you safe?", clear: "All clear" };
  var LEVEL = { emergency: "EMERGENCY", warning: "WARNING", info: "INFORMATION", drill: "DRILL — PRACTICE ONLY" };

  function toast(msg, ms) {
    var t = $("toast"); t.textContent = msg; t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.hidden = true; }, ms || 3500);
  }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function ago(iso) {
    var s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (s < 60) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago"; return Math.round(s / 86400) + " d ago";
  }
  function remember(list, id, key) { if (list.indexOf(id) < 0) { list.push(id); if (list.length > 300) list.splice(0, list.length - 300); LS.set(key, list); } }

  // ---------------------------------------------------------------- talking to the box
  function api(path, opts) {
    opts = opts || {};
    var headers = opts.headers || {};
    if (S.token) headers.Authorization = "Sos " + S.token;
    var init = { method: opts.method || "GET", headers: headers, cache: "no-store", credentials: "same-origin" };
    if (opts.json) { headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.json); }
    if (opts.form) init.body = opts.form;
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) { var e = new Error(d.error || ("HTTP " + r.status)); e.status = r.status; throw e; }
        return d;
      });
    });
  }

  function hello(extra) {
    var body = { secure: SECURE, token: S.token };
    if (extra) for (var k in extra) body[k] = extra[k];
    return api("/sos/api/hello", { method: "POST", json: body }).then(function (d) {
      if (d.token) { S.token = d.token; LS.set("token", d.token); }
      S.info = d.info; LS.set("info", d.info); S.lastHello = Date.now();
      online(true); drawInfo(); gotFeed(d.feed);
      return d;
    });
  }

  function tick() {
    if (S.busy) return;
    if (!S.token || Date.now() - S.lastHello > 60000) { S.busy = true; hello().catch(failed).then(function () { S.busy = false; }); return; }
    fetch("/sos/pulse", { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error("pulse"); return r.json(); })
      .then(function (p) {
        online(true);
        if (p.v !== S.v) return api("/sos/api/feed").then(gotFeed);
      }).catch(function (e) { if (e && e.status === 401) { S.token = ""; LS.set("token", ""); } failed(e); });
  }
  function failed() { S.fails++; if (S.fails >= 3) online(false); }

  function online(ok) {
    if (ok) S.fails = 0;
    var l = $("link");
    l.className = "link " + (ok ? "on" : "off");
    var n = S.feed ? S.feed.listening : 0;
    $("linkText").textContent = ok ? (n > 1 ? n + " phones listening" : "Connected") : "Not connected";
    $("offline").hidden = ok;
  }

  // ---------------------------------------------------------------- what is shown
  function drawInfo() {
    var i = S.info; if (!i) return;
    $("title").textContent = i.title; $("area").textContent = i.area; document.title = i.title + " · " + i.area;
    $("holdN").textContent = i.hold;
    var nums = (i.contacts || []).map(function (c) {
      return '<a class="num" href="tel:' + esc(String(c.number).replace(/[^0-9+]/g, "")) + '"><b>' + esc(c.number) + "</b><span>" + esc(c.name) + "</span></a>";
    }).join("") || '<span class="dim small">The box has no numbers yet — ask the staff.</span>';
    $("nums").innerHTML = nums; $("offlineNums").innerHTML = nums; $("alarmNums").innerHTML = nums;
    $("instr").hidden = !i.instructions; $("instr").textContent = i.instructions || "";
    $("places").innerHTML = (i.places || []).map(function (p) { return '<button data-place="' + esc(p) + '">' + esc(p) + "</button>"; }).join("");
    if (i.me) {
      if (document.activeElement !== $("myName")) $("myName").value = i.me.name || "";
      if (document.activeElement !== $("myPhone")) $("myPhone").value = i.me.phone || "";
    }
  }

  function gotFeed(f) {
    if (!f) return;
    S.feed = f; S.v = f.v; online(true);
    var alerts = f.alerts || [];
    S.myAlert = null;
    alerts.forEach(function (a) { if (a.mine && a.status === "active") S.myAlert = a; });
    drawActive(alerts); drawVoice(f.voice || []);
    if (S.open) {                                          // the alarm on screen: its new state
      var cur = alerts.filter(function (a) { return a.id === S.open.id; })[0];
      if (cur) showAlarm(cur, false);
    }
    if (!$("sent").hidden && S.myAlert) drawCounts($("sentCounts"), S.myAlert);
    alerts.forEach(function (a) {                          // a new alert: the alarm
      if (a.mine || S.seen.indexOf(a.id) >= 0) return;
      var fresh = Date.now() - Date.parse(a.at) < 30 * 60000;
      if (a.status === "active" && fresh && (a.kind !== "checkin" || !a.answer)) {
        remember(S.seen, a.id, "seen");
        api("/sos/api/alerts/" + a.id, { method: "POST", json: { action: "seen" } }).catch(function () {});
        if (!S.open || rank(a) >= rank(S.open)) showAlarm(a, true);
      }
    });
  }
  function rank(a) { return { emergency: 3, warning: 2, info: 1, drill: 0 }[a.level] || 0; }

  function drawActive(alerts) {
    var rows = alerts.filter(function (a) { return a.status === "active" || a.status === "handled"; })
      .concat(alerts.filter(function (a) { return a.status !== "active" && a.status !== "handled"; }).slice(0, 3));
    $("active").innerHTML = rows.map(function (a) {
      var done = a.status !== "active" && a.status !== "handled";
      var st = a.status === "handled" ? " · help is there" : done ? (a.status === "false" ? " · false alarm" : " · over") : "";
      return '<button class="ac ' + esc(a.level) + (done ? " done" : "") + '" data-alert="' + esc(a.id) + '"><span class="ic">' + esc(a.icon) +
        '</span><span class="m"><b>' + (a.mine ? "Your alert: " : "") + esc(a.title) + "</b><small>" + esc([a.place, a.network, a.partner].filter(Boolean).join(" · ")) +
        (a.place || a.network || a.partner ? " · " : "") + ago(a.at) + st + (a.counts.coming ? " · " + a.counts.coming + " coming" : "") +
        '</small></span><span class="go">›</span></button>';
    }).join("");
  }

  function drawCounts(el, a) {
    var c = a.counts || {}; var out = [];
    if (c.coming) out.push("🏃 " + c.coming + " coming to help");
    if (c.seen) out.push("👁 seen by " + c.seen);
    if (c.safe) out.push("✅ " + c.safe + " safe");
    if (c.need) out.push("🆘 " + c.need + " need help");
    el.innerHTML = out.map(function (x) { return "<span>" + esc(x) + "</span>"; }).join("");
  }

  // ---------------------------------------------------------------- sound, vibration, voice
  var ctx = null, siren = null, vib = null;
  function audio() {
    if (!ctx) { var C = window.AudioContext || window.webkitAudioContext; if (C) try { ctx = new C(); } catch (e) { ctx = null; } }
    if (ctx && ctx.state === "suspended") ctx.resume();
    return ctx;
  }
  function arm(loud) {
    var c = audio(); S.armed = true; LS.set("armed", true);
    if (c && loud !== false) beep(c, 880, 0.12, 0.15);
    if ("Notification" in window && SECURE && Notification.permission === "default") { try { Notification.requestPermission(); } catch (e) { /* old */ } }
    $("armBtn").textContent = "Alert sounds are on ✓";
  }
  document.addEventListener("pointerdown", function once() { audio(); document.removeEventListener("pointerdown", once); }, true);

  function beep(c, f, len, vol) {
    var o = c.createOscillator(), g = c.createGain(); o.type = "sine"; o.frequency.value = f; g.gain.value = vol || 0.2;
    o.connect(g); g.connect(c.destination); o.start(); o.stop(c.currentTime + len);
  }
  function startSiren(level) {
    stopSiren(); if (S.muted) return;
    var c = audio(); if (!c) return;
    var g = c.createGain(); g.gain.value = level === "drill" ? 0.06 : 0.22; g.connect(c.destination);
    var o = c.createOscillator(); o.type = level === "emergency" ? "sawtooth" : "sine"; o.connect(g); o.start();
    var t0 = c.currentTime, step = level === "emergency" ? 0.5 : 0.6, i;
    for (i = 0; i < 180; i++) {                              // 90 seconds, then quiet by itself
      var t = t0 + i * step;
      if (level === "emergency") { o.frequency.setValueAtTime(i % 2 ? 1350 : 700, t); o.frequency.linearRampToValueAtTime(i % 2 ? 700 : 1350, t + step); }
      else if (level === "warning") { o.frequency.setValueAtTime(i % 2 ? 0 : 990, t); }
      else { o.frequency.setValueAtTime([660, 880, 1046, 0, 0, 0, 0, 0][i % 8], t); }
    }
    o.stop(t0 + 180 * step);
    siren = { o: o, g: g };
    if (navigator.vibrate && level !== "drill") {
      navigator.vibrate([700, 300, 700, 300, 700]);
      var n = 0; vib = setInterval(function () { if (++n > 30) { clearInterval(vib); return; } navigator.vibrate([700, 300, 700, 300, 700]); }, 3000);
    }
  }
  function stopSiren() {
    if (siren) { try { siren.o.stop(); siren.o.disconnect(); } catch (e) { /* stopped */ } siren = null; }
    if (vib) { clearInterval(vib); vib = null; } if (navigator.vibrate) navigator.vibrate(0);
  }
  function speak(text) {
    if (!$("optSpeak").checked || !("speechSynthesis" in window)) return;
    try { speechSynthesis.cancel(); var u = new SpeechSynthesisUtterance(text); u.rate = 0.95; speechSynthesis.speak(u); } catch (e) { /* none */ }
  }
  function osNotify(title, body, tag) {
    if (!document.hidden || !("Notification" in window) || Notification.permission !== "granted") return;
    var opt = { body: body, tag: tag, renotify: true, requireInteraction: true, icon: "/static/panic/icon.svg", vibrate: [700, 300, 700] };
    if (navigator.serviceWorker && navigator.serviceWorker.controller) {
      navigator.serviceWorker.ready.then(function (r) { r.showNotification(title, opt); }).catch(function () {});
    } else { try { var n = new Notification(title, opt); n.onclick = function () { window.focus(); n.close(); }; } catch (e) { /* old */ } }
  }

  // ---------------------------------------------------------------- the alarm screen
  function showAlarm(a, ring) {
    S.open = a;
    var done = a.status !== "active" && a.status !== "handled";
    var box = $("alarm"); box.hidden = false;
    box.className = "alarm " + a.level + (done ? " done" : "");
    $("alarmLevel").textContent = done ? (a.status === "false" ? "FALSE ALARM" : "OVER") : a.status === "handled" ? "HELP IS THERE" : (LEVEL[a.level] || "ALERT");
    $("alarmIcon").textContent = done ? "✅" : a.icon;
    $("alarmTitle").textContent = a.title;
    var where = [a.place, a.network ? a.network + " Wi-Fi" : "", a.partner ? "at " + a.partner : ""].filter(Boolean).join(" · ");
    $("alarmWhere").textContent = where;
    $("alarmText").textContent = a.text || "";
    $("alarmFrom").textContent = (a.from ? "From " + a.from + " · " : "") + ago(a.at) + (a.phone ? " · ☎ " + a.phone : "");
    drawCounts($("alarmCounts"), a);
    var acts = [];
    if (!done) {
      if (a.kind === "checkin" || (a.official && a.kind !== "clear" && (a.level === "emergency" || a.level === "warning"))) {
        acts.push(btn("safe", "✅ I'm safe", "green", a), btn("need", "🆘 I need help", "amber", a));
      } else if (a.kind !== "clear") {
        acts.push(btn("coming", a.answer === "coming" ? "🏃 You are coming ✓" : "🏃 I'm coming to help", "green", a));
      }
    }
    if (a.lat != null) acts.push('<a class="btn" href="' + mapUrl(a) + '" target="_blank" rel="noopener">🗺 Open in maps</a>');
    $("alarmActions").innerHTML = acts.join("");
    direction(a);
    if (ring && !done) {
      startSiren(a.level);
      speak((LEVEL[a.level] || "Alert") + ". " + a.title + (where ? ". " + where : "") + (a.text ? ". " + a.text : ""));
      osNotify((a.level === "drill" ? "DRILL: " : "") + a.icon + " " + a.title, where || a.text || "Open the emergency app", a.id);
      if (a.lat != null) locate();
    }
    if (done) stopSiren();
  }
  function btn(act, label, cls, a) {
    var on = a.answer === act ? " on" : "";
    return '<button class="btn ' + cls + on + '" data-act="' + act + '" data-id="' + esc(a.id) + '">' + label + "</button>";
  }
  function mapUrl(a) {
    var ua = navigator.userAgent;
    if (/android/i.test(ua)) return "geo:" + a.lat + "," + a.lon + "?q=" + a.lat + "," + a.lon;
    if (/iphone|ipad/i.test(ua)) return "https://maps.apple.com/?q=" + a.lat + "," + a.lon;
    return "https://www.openstreetmap.org/?mlat=" + a.lat + "&mlon=" + a.lon + "#map=18/" + a.lat + "/" + a.lon;
  }
  function direction(a) {
    var box = $("alarmDir");
    if (a.lat == null || !S.pos) { box.hidden = true; return; }
    var R = 6371000, toR = Math.PI / 180, la1 = S.pos.lat * toR, la2 = a.lat * toR, dl = (a.lon - S.pos.lon) * toR;
    var d = 2 * R * Math.asin(Math.sqrt(Math.pow(Math.sin((la2 - la1) / 2), 2) + Math.cos(la1) * Math.cos(la2) * Math.pow(Math.sin(dl / 2), 2)));
    var brg = (Math.atan2(Math.sin(dl) * Math.cos(la2), Math.cos(la1) * Math.sin(la2) - Math.sin(la1) * Math.cos(la2) * Math.cos(dl)) / toR + 360) % 360;
    var names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
    box.hidden = false;
    $("alarmDist").textContent = (d < 1000 ? Math.round(d / 5) * 5 + " m" : (d / 1000).toFixed(1) + " km") + " · " + names[Math.round(brg / 45) % 8];
    $("alarmArrow").style.transform = "rotate(" + Math.round(brg - (S.heading || 0)) + "deg)";
  }
  function locate(cb) {
    if (!SECURE || !navigator.geolocation) { if (cb) cb(null); return; }
    navigator.geolocation.getCurrentPosition(function (p) {
      S.pos = { lat: p.coords.latitude, lon: p.coords.longitude, acc: Math.round(p.coords.accuracy) };
      if (S.open) direction(S.open); if (cb) cb(S.pos);
    }, function () { if (cb) cb(null); }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 20000 });
  }
  window.addEventListener("deviceorientation", function (e) {
    var h = e.webkitCompassHeading != null ? e.webkitCompassHeading : (e.absolute && e.alpha != null ? 360 - e.alpha : null);
    if (h != null) { S.heading = h; if (S.open && S.open.lat != null && !$("alarm").hidden) direction(S.open); }
  });

  $("alarmActions").addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]"); if (!b) return;
    var act = b.getAttribute("data-act");
    api("/sos/api/alerts/" + b.getAttribute("data-id"), { method: "POST", json: { action: act } }).then(function (d) {
      stopSiren(); showAlarm(d.alert, false);
      toast(act === "coming" ? "Thank you — they can see someone is coming." : act === "safe" ? "Thank you — marked safe." :
        "The staff can see you need help. Press SOS to say where you are.", 5000);
    }).catch(function (x) { toast(x.message); });
  });
  $("alarmMute").addEventListener("click", function () { stopSiren(); if ("speechSynthesis" in window) speechSynthesis.cancel(); });
  $("alarmClose").addEventListener("click", function () { stopSiren(); $("alarm").hidden = true; S.open = null; });
  $("active").addEventListener("click", function (e) {
    var b = e.target.closest("[data-alert]"); if (!b || !S.feed) return;
    var a = S.feed.alerts.filter(function (x) { return x.id === b.getAttribute("data-alert"); })[0];
    if (!a) return;
    if (a.mine && a.status === "active") openSent(); else showAlarm(a, false);
  });

  // ---------------------------------------------------------------- the panic button
  var hold = null;
  function holdStart(e) {
    if (e) e.preventDefault();
    if (hold || S.sending) return;
    arm(false);
    var secs = (S.info && S.info.hold) || 2, t0 = Date.now(), ring = $("ring"), last = 0;
    $("sos").classList.add("holding"); $("sosLabel").textContent = "Keep holding…";
    hold = setInterval(function () {
      var p = Math.min(1, (Date.now() - t0) / (secs * 1000));
      ring.style.strokeDashoffset = String(578 * (1 - p));
      var q = Math.floor(p * 4); if (q > last && navigator.vibrate) { navigator.vibrate(40); last = q; }
      if (p >= 1) { holdEnd(true); fire(); }
    }, 50);
  }
  function holdEnd(done) {
    if (!hold) return;
    clearInterval(hold); hold = null;
    $("sos").classList.remove("holding"); $("ring").style.strokeDashoffset = "578";
    $("sosLabel").textContent = done === true ? "Sending…" : "Hold for help";
  }
  var sos = $("sos");
  sos.addEventListener("pointerdown", holdStart);
  ["pointerup", "pointerleave", "pointercancel"].forEach(function (ev) { sos.addEventListener(ev, function () { holdEnd(false); }); });
  sos.addEventListener("keydown", function (e) { if ((e.key === " " || e.key === "Enter") && !e.repeat) holdStart(e); });
  sos.addEventListener("keyup", function () { holdEnd(false); });
  sos.addEventListener("contextmenu", function (e) { e.preventDefault(); });

  function fire() {
    S.sending = true; $("sos").classList.add("busy");
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    api("/sos/api/panic", { method: "POST", json: { kind: "help" } }).then(function (d) {
      S.myAlert = d.alert; remember(S.seen, d.alert.id, "seen");
      openSent(); $("sentReach").textContent = d.new ? "Every phone here is being alerted, and the staff." : "Your alert is still on — this adds to it.";
      locate(function (p) {
        if (!p) { $("geo").textContent = SECURE ? "Your location is not available — tap a place or write where you are." : "Tap a place or write where you are."; return; }
        $("geo").textContent = "📍 Your location is shared" + (p.acc > 0 ? " (±" + p.acc + " m)." : ".");
        act("update", { lat: p.lat, lon: p.lon, accuracy: p.acc });
      });
    }).catch(function (x) {
      toast(x.status ? x.message : "The box does not answer. Call the numbers below.", 7000);
    }).then(function () { S.sending = false; $("sos").classList.remove("busy"); $("sosLabel").textContent = "Hold for help"; });
  }
  function act(action, extra) {
    if (!S.myAlert) return Promise.resolve();
    var body = { action: action }; if (extra) for (var k in extra) body[k] = extra[k];
    return api("/sos/api/alerts/" + S.myAlert.id, { method: "POST", json: body }).then(function (d) { S.myAlert = d.alert; drawCounts($("sentCounts"), d.alert); return d; });
  }
  function openSent() {
    $("sent").hidden = false;
    if (S.myAlert) {
      drawCounts($("sentCounts"), S.myAlert);
      [].forEach.call($("kinds").children, function (b) { b.classList.toggle("on", b.getAttribute("data-kind") === S.myAlert.kind); });
    }
    if (!SECURE) $("geo").textContent = "Tap a place or write where you are.";
  }
  $("kinds").addEventListener("click", function (e) {
    var b = e.target.closest("[data-kind]"); if (!b) return;
    act("update", { kind: b.getAttribute("data-kind") }).then(function () {
      [].forEach.call($("kinds").children, function (x) { x.classList.toggle("on", x === b); }); toast("Updated for everyone.");
    }).catch(function (x) { toast(x.message); });
  });
  $("places").addEventListener("click", function (e) {
    var b = e.target.closest("[data-place]"); if (!b) return;
    act("update", { place: b.getAttribute("data-place") }).then(function () { toast("Place sent."); }).catch(function (x) { toast(x.message); });
  });
  $("placeSend").addEventListener("click", function () {
    var t = $("placeText").value.trim(); if (!t) return;
    act("update", { place: t }).then(function () { toast("Place sent."); $("placeText").value = ""; }).catch(function (x) { toast(x.message); });
  });
  $("sentClose").addEventListener("click", function () { $("sent").hidden = true; });
  $("sentCancel").addEventListener("click", function () {
    if (!S.myAlert || !confirm("Cancel your alert? Everyone will see it was a mistake.")) return;
    act("cancel").then(function () { $("sent").hidden = true; S.myAlert = null; toast("Cancelled. Thank you for telling everyone."); })
      .catch(function (x) { toast(x.message); });
  });

  // ---------------------------------------------------------------- voice notes
  var CAN_REC = SECURE && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder;
  var rec = null;
  function recType() {
    var t = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];
    for (var i = 0; i < t.length; i++) if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t[i])) return t[i];
    return "";
  }
  function recStart(alertId, btnEl) {
    if (rec) return;
    if (!CAN_REC) { S.recAlert = alertId || null; $("recInput").click(); return; }
    arm(false);
    rec = { chunks: [], alert: alertId || null, cancel: false, t0: Date.now(), btn: btnEl, pending: true };
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      if (!rec) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
      var type = recType();
      var mr = type ? new MediaRecorder(stream, { mimeType: type, audioBitsPerSecond: 32000 }) : new MediaRecorder(stream);
      rec.mr = mr; rec.stream = stream; rec.pending = false; rec.t0 = Date.now();
      mr.ondataavailable = function (e) { if (e.data && e.data.size) rec.chunks.push(e.data); };
      mr.onstop = function () {
        var r = rec; rec = null; stream.getTracks().forEach(function (t) { t.stop(); });
        if (!r) return;
        $("recBox").hidden = true; if (r.btn) r.btn.classList.remove("recording");
        var secs = Math.round((Date.now() - r.t0) / 1000);
        if (r.cancel || secs < 1) { toast(r.cancel ? "Not sent." : "Hold the button while you speak."); return; }
        send(new Blob(r.chunks, { type: (mr.mimeType || type || "audio/webm").split(";")[0] }), secs, r.alert);
      };
      mr.start(250);
      $("recBox").hidden = false; if (btnEl) btnEl.classList.add("recording");
      var max = (S.info && S.info.voice_seconds) || 60;
      rec.timer = setInterval(function () {
        if (!rec) return;
        var s = Math.floor((Date.now() - rec.t0) / 1000);
        $("recTime").textContent = Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
        if (s >= max) recStop(false);
      }, 200);
    }).catch(function () { rec = null; toast("Allow the microphone to send voice notes."); });
  }
  function recStop(cancel) {
    if (!rec || rec.stopping) return;                      // pointerup and pointerleave both come: once only
    if (rec.pending) { rec = null; return; }
    rec.stopping = true; clearInterval(rec.timer); rec.cancel = !!cancel;
    try { rec.mr.stop(); } catch (e) { $("recBox").hidden = true; rec = null; }
  }
  function send(blob, secs, alertId) {
    var fd = new FormData();
    var ext = /mp4/.test(blob.type) ? "m4a" : /ogg/.test(blob.type) ? "ogg" : /webm/.test(blob.type) ? "webm" : "audio";
    fd.append("audio", blob, "voice." + ext); fd.append("seconds", String(secs || 0));
    if (alertId) fd.append("alert", alertId);
    toast("Sending your voice note…", 8000);
    api("/sos/api/voice", { method: "POST", form: fd }).then(function (d) {
      remember(S.heard, d.voice.id, "heard"); toast("Voice note sent to everyone."); tick();
    }).catch(function (x) { toast(x.message || "Could not send it."); });
  }
  function holdRec(el, alertFn) {
    var startX = 0;
    el.addEventListener("pointerdown", function (e) { e.preventDefault(); startX = e.clientX; recStart(alertFn(), el); });
    el.addEventListener("pointerup", function () { recStop(false); });
    el.addEventListener("pointercancel", function () { recStop(true); });
    el.addEventListener("pointerleave", function (e) { if (rec && Math.abs(e.clientX - startX) > 60) recStop(true); else recStop(false); });
    el.addEventListener("contextmenu", function (e) { e.preventDefault(); });
  }
  holdRec($("rec"), function () { return null; });
  holdRec($("sentRec"), function () { return S.myAlert ? S.myAlert.id : null; });
  if (!CAN_REC) {
    $("rec").hidden = true; $("recFile").hidden = false;
    $("sentRec").querySelector("span:last-child").textContent = "Record what happened";
  }
  $("recInput").addEventListener("change", function () {
    var f = this.files && this.files[0]; if (f) send(f, 0, S.recAlert || (S.myAlert && !$("sent").hidden ? S.myAlert.id : null));
    this.value = ""; S.recAlert = null;
  });

  var player = new Audio(), queue = [], playing = null;
  player.addEventListener("ended", next); player.addEventListener("error", next);
  function next() { playing = null; drawVoice(); if (queue.length) play(queue.shift()); }
  function play(v) {
    stopSiren(); playing = v.id; remember(S.heard, v.id, "heard");
    player.src = v.url; var p = player.play(); if (p && p.catch) p.catch(function () { playing = null; drawVoice(); });
    drawVoice();
  }
  function drawVoice(list) {
    if (list) S.voice = list; list = S.voice || [];
    $("voice").innerHTML = list.length ? list.map(function (v) {
      var isNew = S.heard.indexOf(v.id) < 0;
      return '<div class="vn' + (isNew ? " new" : "") + '"><button data-play="' + esc(v.id) + '" aria-label="Play">' + (playing === v.id ? "⏸" : "▶") +
        '</button><div class="m"><b>' + esc(v.from || "Someone") + "</b><small>" + (v.seconds ? v.seconds + " s · " : "") + ago(v.at) +
        (v.network ? " · " + esc(v.network) : "") + "</small></div></div>";
    }).join("") : '<div class="dim small">None in the last 24 hours.</div>';
    if (arguments.length && list.length) {                 // new ones arrived: play them (when allowed)
      list.slice().reverse().forEach(function (v) {
        if (S.heard.indexOf(v.id) >= 0 || playing === v.id || queue.some(function (q) { return q.id === v.id; })) return;
        var fresh = Date.now() - Date.parse(v.at) < 10 * 60000;
        if (!fresh) return;
        if ($("optVoice").checked && S.armed && ctx) { if (playing) queue.push(v); else play(v); }
        else { var c = audio(); if (c && !S.muted) beep(c, 740, 0.25, 0.2); }
      });
    }
  }
  $("voice").addEventListener("click", function (e) {
    var b = e.target.closest("[data-play]"); if (!b) return;
    var id = b.getAttribute("data-play");
    if (playing === id) { player.pause(); playing = null; drawVoice(); return; }
    var v = (S.voice || []).filter(function (x) { return x.id === id; })[0]; if (v) { queue = []; play(v); }
  });

  // ---------------------------------------------------------------- you, settings
  ["optVoice", "optSpeak", "optAwake"].forEach(function (k) {
    var saved = LS.get(k, null); if (saved !== null) $(k).checked = saved;
    $(k).addEventListener("change", function () { LS.set(k, this.checked); if (k === "optAwake") awake(); });
  });
  var lock = null;
  function awake() {
    if (!$("optAwake").checked) { if (lock) { lock.release(); lock = null; } return; }
    if (!("wakeLock" in navigator)) { toast("This phone can't keep the screen on from a web page."); $("optAwake").checked = false; return; }
    navigator.wakeLock.request("screen").then(function (l) { lock = l; }).catch(function () { /* later */ });
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { if ($("optAwake").checked) awake(); tick(); } });
  $("saveMe").addEventListener("click", function () {
    hello({ name: $("myName").value, phone: $("myPhone").value }).then(function () { toast("Saved."); }).catch(function (x) { toast(x.message); });
  });
  $("armBtn").addEventListener("click", function () { arm(true); toast("You will hear alerts while this page is open."); });
  $("testSiren").addEventListener("click", function () { arm(false); S.muted = false; startSiren("emergency"); setTimeout(stopSiren, 2500); });
  if (!SECURE) {
    $("secureHint").hidden = false;
    $("secureLink").href = "https://" + (document.body.getAttribute("data-host") || location.host) + "/sos/";
  }
  if (LS.get("armed", false)) $("armBtn").textContent = "Alert sounds are on ✓";
  if ("serviceWorker" in navigator && SECURE) navigator.serviceWorker.register("/sos/sw.js", { scope: "/sos/" }).catch(function () {});

  if (S.info) drawInfo();
  hello().catch(function (x) {
    failed(); failed(); failed();
    if (x && x.status === 403) { $("linkText").textContent = "Not on this Wi-Fi"; toast(x.message, 8000); }
  });
  setInterval(tick, 3000);
})();
