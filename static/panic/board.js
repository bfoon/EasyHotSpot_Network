/* Community emergency › Emergency board: live alerts (from the pulse), the staff's answers, voice to everyone. */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var csrf = $("#csrf").value;
  var state = JSON.parse($("#pbState").textContent);
  var seen = {}, v = state.v, ctx = null, siren = null;
  state.alerts.forEach(function (a) { seen[a.id] = 1; });

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function ago(iso) { var s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000); return s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; }
  function left(iso) { var h = (Date.parse(iso) - Date.now()) / 3600000; return h > 1 ? "deleted in " + Math.round(h) + " h" : "deleted in " + Math.max(1, Math.round(h * 60)) + " min"; }
  var LVL = { emergency: "danger", warning: "warning", info: "primary", drill: "secondary" };

  function post(data, file) {
    var fd = new FormData(); for (var k in data) fd.append(k, data[k]);
    if (file) fd.append("audio", file.blob, file.name);
    return fetch("/panic/", { method: "POST", body: fd, headers: { "X-CSRFToken": csrf, Accept: "application/json" }, credentials: "same-origin" })
      .then(function (r) { return r.json(); }).then(function (d) { refresh(); return d; });
  }

  function card(a) {
    var who = function (k, label) { var n = (a.who && a.who[k]) || []; return n.length ? '<div class="small"><b>' + label + ":</b> " + n.map(esc).join(", ") + "</div>" : ""; };
    var spot = a.lat != null ? '<a class="btn btn-sm btn-outline-dark" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=' + a.lat + "&mlon=" + a.lon + "#map=18/" + a.lat + "/" + a.lon +
      '"><i class="bi bi-geo-alt"></i> Map' + (a.accuracy ? " (±" + a.accuracy + " m)" : "") + '</a> <span class="mono small text-muted">' + a.lat.toFixed(5) + ", " + a.lon.toFixed(5) + "</span>" : "";
    var voice = (a.voice || []).map(function (x) { return '<div class="pb-vn"><audio controls preload="none" src="' + esc(x.url) + '"></audio><span class="small text-muted">' + esc(x.from) + " · " + ago(x.at) + "</span></div>"; }).join("");
    var notes = (a.notes || []).map(function (n) { return '<div class="small"><b>' + esc(n.name) + ":</b> " + esc(n.text) + "</div>"; }).join("");
    var c = a.counts || {}, asks = a.kind === "checkin" || (a.official && (a.level === "emergency" || a.level === "warning"));
    return '<div class="pb-alert lvl-' + esc(a.level) + (a.status === "handled" ? " handled" : "") + '" data-id="' + esc(a.id) + '">' +
      '<div class="pb-ic">' + esc(a.icon) + '</div><div class="pb-main">' +
      '<div class="d-flex flex-wrap align-items-center gap-2"><span class="badge text-bg-' + (LVL[a.level] || "dark") + '">' + esc(a.level === "drill" ? "DRILL" : a.level.toUpperCase()) + "</span>" +
      (a.status === "handled" ? '<span class="badge text-bg-success">help is there</span>' : "") + (a.partner ? '<span class="badge text-bg-light border">' + esc(a.partner) + "</span>" : "") +
      '<span class="small text-muted ms-auto" data-ago="' + esc(a.at) + '">' + ago(a.at) + "</span></div>" +
      "<h2>" + esc(a.title) + "</h2>" +
      '<div class="pb-where">' + esc([a.place, a.network ? a.network + " Wi-Fi" : ""].filter(Boolean).join(" · ") || "Place not given yet") + "</div>" +
      (a.text ? '<div class="pb-text">' + esc(a.text) + "</div>" : "") +
      '<div class="small mt-1">' + (a.from ? "From <b>" + esc(a.from) + "</b>" : "") + (a.phone ? ' · <a href="tel:' + esc(a.phone) + '">☎ ' + esc(a.phone) + "</a>" : "") + "</div>" +
      (spot ? '<div class="mt-2">' + spot + "</div>" : "") +
      '<div class="pb-counts">' + (a.source === "app" || a.source === "partner" ? "<span>🏃 " + (c.coming || 0) + " coming</span>" : "") + "<span>👁 seen by " + (c.seen || 0) + "</span>" +
      (asks || c.safe ? "<span>✅ " + (c.safe || 0) + " safe</span>" : "") + (asks || c.need ? "<span>🆘 " + (c.need || 0) + " need help</span>" : "") +
      (a.reached ? "<span>📡 reached " + a.reached + "</span>" : "") + "</div>" +
      who("coming", "Coming") + who("need", "Need help") + who("safe", "Safe") + voice + notes +
      '<div class="pb-acts">' +
      (a.kind !== "checkin" && a.kind !== "clear" && a.source === "app" ? '<button class="btn btn-sm btn-success" data-act="coming">🏃 Staff coming</button><button class="btn btn-sm btn-outline-success" data-act="handled">Help is there</button>' : "") +
      '<button class="btn btn-sm btn-danger pb-rec" data-pb-rec="' + esc(a.id) + '"><i class="bi bi-mic-fill"></i> Hold to answer by voice</button>' +
      '<button class="btn btn-sm btn-outline-secondary" data-act="ended">Close</button>' +
      (a.source === "app" ? '<button class="btn btn-sm btn-outline-secondary" data-act="false">False alarm</button>' : "") +
      '<form class="pb-note" data-note="' + esc(a.id) + '"><input class="form-control form-control-sm" maxlength="300" placeholder="Note for responders"><button class="btn btn-sm btn-light">Add</button></form>' +
      "</div></div></div>";
  }

  function draw() {
    var box = $("#pbAlerts");
    box.innerHTML = state.alerts.length ? state.alerts.map(card).join("") :
      '<div class="pb-quiet"><i class="bi bi-shield-check"></i><div><b>All quiet.</b> When someone presses SOS, it appears here with a siren.</div></div>';
    $("#pbListen").textContent = state.listening.total; $("#pbResp").textContent = state.listening.responders; $("#pbToday").textContent = state.today;
    $("#pbNets").textContent = state.listening.by_network.map(function (n) { return (n.network_name || "other") + ": " + n.n; }).join(" · ");
    $("#pbVoice").innerHTML = state.voice.length ? state.voice.map(function (x) {
      return '<div class="pb-vn"><audio controls preload="none" src="' + esc(x.url) + '"></audio><span class="small text-muted">' + esc(x.from) + " · " + ago(x.at) + " · " + left(x.expires) + "</span></div>";
    }).join("") : '<div class="small text-muted">None in the last 24 hours.</div>';
  }

  function refresh() {
    return fetch("/panic/state/", { credentials: "same-origin", cache: "no-store" }).then(function (r) { return r.json(); }).then(function (s) {
      var fresh = s.alerts.filter(function (a) { return !seen[a.id] && a.status === "active"; });
      s.alerts.forEach(function (a) { seen[a.id] = 1; });
      var playing = [].some.call(document.querySelectorAll("#pbAlerts audio"), function (x) { return !x.paused; });
      var typing = document.activeElement && document.activeElement.closest && document.activeElement.closest("#pbAlerts");
      state = s; v = s.v;
      if (!playing && !typing && !rec) draw();
      if (fresh.length) alarm(fresh[0]);
    });
  }
  function alarm(a) {
    document.title = "🚨 " + a.title;
    if (!$("#pbSound").checked || a.level === "drill") return;
    try {
      var C = window.AudioContext || window.webkitAudioContext; ctx = ctx || new C(); ctx.resume();
      var o = ctx.createOscillator(), g = ctx.createGain(); g.gain.value = 0.18; o.type = "sawtooth"; o.connect(g); g.connect(ctx.destination); o.start();
      for (var i = 0; i < 24; i++) o.frequency.setValueAtTime(i % 2 ? 1350 : 700, ctx.currentTime + i * 0.5);
      o.stop(ctx.currentTime + 12); siren = o;
    } catch (e) { /* no sound */ }
  }
  setInterval(function () {
    fetch("/sos/pulse", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (p) { if (p.v !== v) refresh(); }).catch(function () {});
    [].forEach.call(document.querySelectorAll("[data-ago]"), function (e) { e.textContent = ago(e.getAttribute("data-ago")); });
  }, 3000);

  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]");
    if (b) {
      var id = b.closest("[data-id]").getAttribute("data-id"), act = b.getAttribute("data-act");
      if (act === "false" && !confirm("Close it as a false alarm?")) return;
      if (siren) try { siren.stop(); } catch (x) { /* done */ }
      post({ action: act, id: id });
      return;
    }
    var t = e.target.closest("[data-pb-tab]");
    if (t) {
      [].forEach.call(document.querySelectorAll("[data-pb-tab]"), function (x) { x.classList.toggle("active", x === t); });
      [].forEach.call(document.querySelectorAll("[data-pb-pane]"), function (p) { p.hidden = p.getAttribute("data-pb-pane") !== t.getAttribute("data-pb-tab"); });
    }
  });
  document.addEventListener("submit", function (e) {
    var f = e.target.closest("[data-note]"); if (!f) return;
    e.preventDefault(); var i = f.querySelector("input"); if (!i.value.trim()) return;
    post({ action: "note", id: f.getAttribute("data-note"), text: i.value.trim() }); i.value = "";
  });

  // the staff's own voice: hold to talk (secure address), or a recording
  var rec = null;
  function start(btn) {
    if (!(window.isSecureContext && navigator.mediaDevices && window.MediaRecorder)) { alert("Recording needs the secure address (https://). Use “Send a recording” instead."); return; }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var mr = new MediaRecorder(stream), chunks = [];
      rec = { mr: mr, t0: Date.now(), id: btn.getAttribute("data-pb-rec") || "", btn: btn };
      mr.ondataavailable = function (e) { if (e.data.size) chunks.push(e.data); };
      mr.onstop = function () {
        stream.getTracks().forEach(function (t) { t.stop(); });
        var r = rec; rec = null; btn.classList.remove("btn-dark"); $("#pbRecState").textContent = "";
        var secs = Math.round((Date.now() - r.t0) / 1000); if (secs < 1) return;
        var type = (mr.mimeType || "audio/webm").split(";")[0];
        post({ action: "voice", id: r.id, seconds: secs }, { blob: new Blob(chunks, { type: type }), name: "staff." + (/mp4/.test(type) ? "m4a" : "webm") })
          .then(function (d) { $("#pbRecState").textContent = d.message || ""; });
      };
      mr.start(250); btn.classList.add("btn-dark"); $("#pbRecState").textContent = "Recording… release to send";
    }).catch(function () { alert("Allow the microphone to talk to everyone."); });
  }
  function stop() { if (rec && !rec.stopping) { rec.stopping = true; try { rec.mr.stop(); } catch (e) { rec = null; } } }
  document.addEventListener("pointerdown", function (e) { var b = e.target.closest("[data-pb-rec]"); if (b && !rec) { e.preventDefault(); start(b); } });
  document.addEventListener("pointerup", stop); document.addEventListener("pointercancel", stop);
  document.addEventListener("change", function (e) {
    if (!e.target.matches("[data-pb-file]") || !e.target.files.length) return;
    var f = e.target.files[0];
    post({ action: "voice", id: "" }, { blob: f, name: f.name }).then(function (d) { $("#pbRecState").textContent = d.message || ""; });
    e.target.value = "";
  });
  draw();
})();
