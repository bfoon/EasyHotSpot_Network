/* EHS Talk — calls (SIP over WebSocket + WebRTC, through the box), messages, voice notes.
   Everything a person typed is put on the page as text, never as HTML. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var APP = $("app"), D = APP.dataset;
  var SUPPORT = D.support, SUPPORT_NAME = D.supportName, ECHO = D.echo, SITE = D.site;
  var TOKEN_KEY = "ehs_talk_token";
  var token = null, me = null, ua = null, session = null, chats = [], openWith = null, openAs = "", since = 0;
  var pollTimer = null, callTimer = null, ringer = null, names = {};

  // ---------------------------------------------------------------- helpers
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function icon(name) { return el("i", "bi bi-" + name); }
  function show(id) { ["signin", "main", "chat"].forEach(function (s) { $(s).hidden = s !== id; }); }
  function toast(msg, ms) { var t = $("toast"); t.textContent = msg; t.hidden = false; clearTimeout(t._h); t._h = setTimeout(function () { t.hidden = true; }, ms || 2600); }
  function initials(name, num) {
    var n = (name || "").trim(); if (!n) return num ? String(num).slice(-2) : "?";
    var p = n.split(/\s+/); return (p[0][0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase();
  }
  function color(s) { var h = 0; s = String(s || ""); for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return "hsl(" + (h % 360) + ",45%,45%)"; }
  function avatar(node, name, num) { node.textContent = initials(name, num); node.style.background = color(num || name); }
  function label(num) { return num === SUPPORT ? SUPPORT_NAME : (names[num] || ""); }
  function pretty(num) { num = String(num || ""); if (num.length === 6) return num.slice(0, 2) + " " + num.slice(2);
    if (num.length === 5) return num.slice(0, 2) + " " + num.slice(2); return num; }
  function hhmm(iso) { var d = new Date(iso); return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  function dayOf(iso) { var d = new Date(iso), t = new Date(); var y = new Date(); y.setDate(t.getDate() - 1);
    if (d.toDateString() === t.toDateString()) return "Today"; if (d.toDateString() === y.toDateString()) return "Yesterday";
    return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }); }
  function when(iso) { var d = new Date(iso); return d.toDateString() === new Date().toDateString() ? hhmm(iso) : dayOf(iso); }
  function mmss(s) { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2); }

  function api(path, opts) {
    opts = opts || {};
    var h = opts.headers || {};
    if (token) h.Authorization = "Talk " + token;
    var body = opts.body;
    if (body && !(body instanceof FormData)) { h["Content-Type"] = "application/json"; body = JSON.stringify(body); }
    return fetch("/talk/api/" + path, { method: opts.method || (body ? "POST" : "GET"), headers: h, body: body, credentials: "same-origin" })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          if (r.status === 401 && token) { signOut(true); throw new Error("Sign in again."); }
          if (!r.ok) throw new Error(j.error || ("The box said " + r.status));
          return j;
        });
      });
  }

  // ---------------------------------------------------------------- sign in
  var how = "voucher";
  document.querySelectorAll(".seg button").forEach(function (b) {
    b.addEventListener("click", function () {
      how = b.dataset.how;
      document.querySelectorAll(".seg button").forEach(function (x) { x.classList.toggle("on", x === b); });
      document.querySelectorAll("[data-for]").forEach(function (x) { x.hidden = x.dataset.for !== how; });
    });
  });
  $("signinForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var f = e.target, err = $("signinErr");
    err.textContent = "";
    api("signin", { body: { how: how, code: f.code.value, user: f.user.value, password: f.password.value, name: f.name.value } })
      .then(function (j) { token = j.token; try { localStorage.setItem(TOKEN_KEY, token); } catch (x) {} start(j.me); })
      .catch(function (x) { err.textContent = x.message; });
  });

  function signOut(quiet) {
    try { localStorage.removeItem(TOKEN_KEY); } catch (x) {}
    if (token && !quiet) api("signout", { method: "POST", body: {} }).catch(function () {});
    token = null; me = null;
    if (ua) { try { ua.stop(); } catch (x) {} ua = null; }
    clearInterval(pollTimer);
    show("signin");
  }

  // ---------------------------------------------------------------- start
  function start(card) {
    me = card;
    avatar($("meAv"), me.name, me.number);
    $("meName").textContent = me.name;
    $("meNum").textContent = me.number + " · " + (me.can.onnet ? "calls & messages" : me.can.support ? SUPPORT_NAME + " only" : "no calls");
    show("main");
    loadChats();
    loadCalls();
    clearInterval(pollTimer);
    pollTimer = setInterval(poll, 3000);
    connectSip();
    if ("Notification" in window && Notification.permission === "default") {
      setTimeout(function () { try { Notification.requestPermission(); } catch (x) {} }, 4000);
    }
  }

  // ---------------------------------------------------------------- calls (SIP)
  function connectSip() {
    var secure = window.isSecureContext;
    $("secureNote").hidden = !!secure;
    if (!secure) { $("secureLink").href = "https://" + location.host + "/talk/app/"; }
    if (!me.sip || !secure || !window.JsSIP) return;
    var wsUrl = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + me.sip.ws_path;
    try {
      ua = new JsSIP.UA({
        sockets: [new JsSIP.WebSocketInterface(wsUrl)],
        uri: "sip:" + me.sip.user + "@" + location.hostname,
        password: me.sip.password, display_name: me.name, register: true, session_timers: false,
        register_expires: 300, connection_recovery_min_interval: 2, connection_recovery_max_interval: 20,
      });
    } catch (x) { toast("Calls are not available: " + x.message); return; }
    ua.on("registered", function () { $("regState").classList.add("on"); $("regState").title = "Ready for calls"; });
    ua.on("unregistered", function () { $("regState").classList.remove("on"); });
    ua.on("registrationFailed", function (e) { $("regState").classList.remove("on"); toast("Calls: " + (e.cause || "can't sign in")); });
    ua.on("disconnected", function () { $("regState").classList.remove("on"); });
    ua.on("newRTCSession", function (e) {
      if (e.originator === "remote") {
        if (session) { e.session.terminate({ status_code: 486, reason_phrase: "Busy Here" }); return; }
        incoming(e.session, e.request);
      }
    });
    ua.start();
  }

  var PC = { iceServers: [], rtcpMuxPolicy: "require", bundlePolicy: "max-bundle" };

  function call(number, name) {
    number = String(number || "").replace(/[^\d+]/g, "");
    if (!number) return;
    if (!me.sip) { toast("Your plan doesn't include calls."); return; }
    if (!window.isSecureContext) { toast("Open the secure address to call (see the note at the top)."); return; }
    if (!ua || !ua.isRegistered()) { toast("Connecting to the call server… try again in a moment."); return; }
    if (session) return;
    var s = ua.call("sip:" + number + "@" + location.hostname,
                    { mediaConstraints: { audio: true, video: false }, pcConfig: PC, rtcOfferConstraints: { offerToReceiveAudio: 1 } });
    callScreen(s, number, name || label(number), false);
  }

  function incoming(s, req) {
    var num = (req && req.from && req.from.uri && req.from.uri.user) || "";
    var name = (req && req.from && req.from.display_name) || label(num);
    callScreen(s, num, name, true);
    notify("Call from " + (name || pretty(num)), "Tap to answer", "call");
    startRinging();
  }

  function callScreen(s, num, name, isIncoming) {
    session = s;
    // the box is on the same network: its own address is all a call needs. Send as soon as the candidates stop
    // coming (a phone with a VPN or IPv6 can otherwise keep gathering for many seconds before anything rings)
    var iceT = null;
    s.on("icecandidate", function (e) { clearTimeout(iceT); iceT = setTimeout(e.ready, 300); });
    var c = $("call");
    avatar($("callAv"), name, num);
    $("callName").textContent = name || pretty(num);
    $("callNum").textContent = name ? pretty(num) : "";
    $("callState").textContent = isIncoming ? "Incoming call" : "Calling…";
    $("answerBtn").hidden = !isIncoming;
    $("callKeys").hidden = true;
    $("muteBtn").classList.remove("on");
    c.classList.toggle("ringing", !!isIncoming);
    c.hidden = false;
    var t0 = null;
    function attach() {
      var pc = s.connection; if (!pc) return;
      pc.addEventListener("track", function (ev) { $("remoteAudio").srcObject = ev.streams[0]; });
      pc.getReceivers && pc.getReceivers().forEach(function (r) {
        if (r.track) { var ms = new MediaStream([r.track]); $("remoteAudio").srcObject = ms; }
      });
    }
    if (s.connection) attach(); else s.on("peerconnection", attach);
    s.on("progress", function () { if (!isIncoming) $("callState").textContent = "Ringing…"; });
    s.on("accepted", function () { stopRinging(); });
    s.on("confirmed", function () {
      stopRinging(); c.classList.remove("ringing"); $("answerBtn").hidden = true;
      t0 = Date.now(); attach();
      callTimer = setInterval(function () { $("callState").textContent = mmss((Date.now() - t0) / 1000); }, 500);
    });
    function done(e) {
      stopRinging(); clearInterval(callTimer);
      var why = e && e.cause;
      var msg = { "Busy": "Busy", "Rejected": "Declined", "Unavailable": "Not reachable right now", "Not Found": "No such number",
                  "Canceled": "Missed", "No Answer": "No answer", "Address Incomplete": "No such number",
                  "Authentication Error": "Calls: sign in again", "User Denied Media Access": "Allow the microphone to call" }[why];
      $("callState").textContent = t0 ? "Call ended · " + mmss((Date.now() - t0) / 1000) : (msg || why || "Call ended");
      setTimeout(function () {
        c.hidden = true; session = null; loadCalls();
        if (!t0 && !isIncoming && num && why !== "Canceled" && num !== ECHO) offerVoiceNote(num, name, msg || why);
      }, 1400);
    }
    s.on("ended", done);
    s.on("failed", done);
  }

  function offerVoiceNote(num, name, why) {
    sheet(function (b) {
      b.appendChild(el("h3", "", (name || pretty(num)) + ": " + (why || "no answer")));
      b.appendChild(el("p", "muted", "Leave a voice note or a message — it waits for them."));
      var go = el("button", "btn primary wide", "Write or record");
      go.addEventListener("click", function () { closeSheet(); openChat(num, name); });
      b.appendChild(go);
    });
  }

  $("answerBtn").addEventListener("click", function () {
    if (!session) return;
    stopRinging();
    session.answer({ mediaConstraints: { audio: true, video: false }, pcConfig: PC });
  });
  $("hangBtn").addEventListener("click", function () { if (session) { try { session.terminate(); } catch (x) { $("call").hidden = true; session = null; } } });
  $("muteBtn").addEventListener("click", function () {
    if (!session) return;
    var m = session.isMuted().audio;
    if (m) session.unmute({ audio: true }); else session.mute({ audio: true });
    this.classList.toggle("on", !m);
  });
  $("keysBtn").addEventListener("click", function () { $("callKeys").hidden = !$("callKeys").hidden; });
  document.querySelectorAll("[data-dtmf]").forEach(function (b) {
    b.addEventListener("click", function () { if (session) try { session.sendDTMF(b.dataset.dtmf); } catch (x) {} });
  });

  // a ring made on the phone itself (no sound file to download)
  function startRinging() {
    try {
      var AC = window.AudioContext || window.webkitAudioContext; if (!AC) return;
      var ctx = new AC(), on = true;
      ringer = { ctx: ctx, stop: function () { on = false; ctx.close(); } };
      (function burst() {
        if (!on) return;
        [0, 0.4].forEach(function (d) {
          var o = ctx.createOscillator(), g = ctx.createGain();
          o.frequency.value = 440; o.connect(g); g.connect(ctx.destination);
          g.gain.setValueAtTime(0.0001, ctx.currentTime + d); g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + d + 0.03);
          g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + d + 0.35);
          o.start(ctx.currentTime + d); o.stop(ctx.currentTime + d + 0.36);
        });
        if (navigator.vibrate) navigator.vibrate([400, 200, 400]);
        setTimeout(burst, 2500);
      })();
    } catch (x) {}
  }
  function stopRinging() { if (ringer) { try { ringer.stop(); } catch (x) {} ringer = null; } if (navigator.vibrate) navigator.vibrate(0); }

  function notify(title, body, tag) {
    if (!document.hidden || !("Notification" in window) || Notification.permission !== "granted") return;
    try { var n = new Notification(title, { body: body, tag: tag, icon: "/static/talk/icon.svg" }); n.onclick = function () { window.focus(); n.close(); }; } catch (x) {}
  }

  // ---------------------------------------------------------------- chats
  function loadChats() { return api("chats").then(function (j) { chats = j.chats; since = j.now; renderChats(); }).catch(function () {}); }

  function renderChats() {
    var list = $("chatList"); list.textContent = "";
    var unread = 0;
    chats.forEach(function (c) {
      if (c.name) names[c.with] = c.name;
      if (c.with === SUPPORT) { unread += c.unread; return; }
      unread += c.unread;
      var row = el("button", "row");
      var av = el("span", "av"); avatar(av, c.name, c.with); row.appendChild(av);
      var t = el("span", "t"); t.appendChild(el("b", "", c.name || pretty(c.with)));
      var l = c.last, prev = el("small");
      if (l.mine) { var tick = icon(l.read ? "check2-all" : l.sent ? "check2" : "clock"); prev.appendChild(tick); prev.appendChild(document.createTextNode(" ")); }
      prev.appendChild(document.createTextNode(l.kind === "voice" ? "🎤 Voice note" : l.kind === "image" ? "📷 Picture" : l.kind === "file" ? "📎 File" : l.text));
      t.appendChild(prev); row.appendChild(t);
      var r = el("span", "r" + (c.unread ? " unread" : "")); r.appendChild(el("span", "", when(l.at)));
      if (c.unread) { r.appendChild(el("br")); r.appendChild(el("span", "n", String(c.unread))); }
      row.appendChild(r);
      row.addEventListener("click", function () { openChat(c.with, c.name); });
      list.appendChild(row);
    });
    var sup = chats.filter(function (c) { return c.with === SUPPORT; })[0];
    var sr = $("supportRow").querySelector("small");
    sr.textContent = sup ? (sup.last.mine ? "You: " : "") + (sup.last.text || "Voice note") : "Questions, problems, buying more time — write or call";
    $("chatEmpty").hidden = chats.length > 0;
    var b = $("unread"); b.hidden = !unread; b.textContent = unread;
    document.title = unread ? "(" + unread + ") EHS Talk" : "EHS Talk";
  }

  $("supportRow").addEventListener("click", function () { openChat(SUPPORT, SUPPORT_NAME); });

  function openChat(num, name) {
    openWith = String(num); openAs = "";
    if (name) names[openWith] = name;
    var nm = name || label(openWith);
    avatar($("chatAv"), nm, openWith);
    $("chatAv").classList.toggle("sup", openWith === SUPPORT);
    $("chatName").textContent = nm || pretty(openWith);
    $("chatNum").textContent = openWith === SUPPORT ? "Answers as soon as someone is free" : pretty(openWith);
    $("msgs").textContent = "";
    show("chat");
    $("msgText").value = ""; composerState();
    loadThread(true);
  }
  $("chatBack").addEventListener("click", function () { openWith = null; show("main"); loadChats(); });
  $("chatCall").addEventListener("click", function () { call(openWith, label(openWith)); });

  var lastDay = "";
  function loadThread(full) {
    if (!openWith) return;
    return api("thread?with=" + encodeURIComponent(openWith)).then(function (j) {
      var box = $("msgs"), atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
      box.textContent = ""; lastDay = "";
      j.messages.forEach(function (m) { box.appendChild(bubble(m)); });
      if (full || atEnd) box.scrollTop = box.scrollHeight;
    }).catch(function (x) { toast(x.message); });
  }

  function bubble(m) {
    var frag = document.createDocumentFragment();
    var d = dayOf(m.at);
    if (d !== lastDay) { frag.appendChild(el("div", "day", d)); lastDay = d; }
    var b = el("div", "b" + (m.mine ? " me" : ""));
    var src = m.file ? m.file + "?t=" + encodeURIComponent(token) : "";
    if (m.kind === "voice" && src) b.appendChild(voice(src, m.seconds));
    else if (m.kind === "image" && src) { var a = el("a"); a.href = src; a.target = "_blank"; var img = el("img"); img.src = src; img.alt = "Picture"; img.loading = "lazy"; a.appendChild(img); b.appendChild(a); }
    else if (m.kind === "file" && src) { var f = el("a", "file"); f.href = src; f.target = "_blank"; f.appendChild(icon("paperclip")); f.appendChild(document.createTextNode(" File (" + Math.ceil(m.size / 1024) + " KB)")); b.appendChild(f); }
    if (m.text) b.appendChild(el("div", "", m.text));
    var meta = el("span", "meta", (!m.mine && openWith === SUPPORT && m.from_name && m.from_name !== SUPPORT_NAME ? m.from_name + " · " : "") + hhmm(m.at) + " ");
    if (m.mine) { var t = icon(m.read ? "check2-all" : m.sent ? "check2" : "clock"); if (m.read) t.classList.add("read"); meta.appendChild(t); }
    b.appendChild(meta);
    frag.appendChild(b);
    return frag;
  }

  function voice(src, secs) {
    var w = el("div", "voice"), btn = el("button"), bar = el("span", "bar"), fill = el("i"), t = el("small", "", mmss(secs || 0));
    btn.appendChild(icon("play-fill")); btn.setAttribute("aria-label", "Play the voice note");
    bar.appendChild(fill); w.appendChild(btn); w.appendChild(bar); w.appendChild(t);
    var a = null;
    btn.addEventListener("click", function () {
      if (!a) {
        a = new Audio(src);
        a.addEventListener("timeupdate", function () { if (a.duration) fill.style.width = (100 * a.currentTime / a.duration) + "%"; t.textContent = mmss(a.currentTime); });
        a.addEventListener("ended", function () { btn.firstChild.className = "bi bi-play-fill"; fill.style.width = "0"; t.textContent = mmss(secs || a.duration || 0); });
      }
      if (a.paused) { a.play(); btn.firstChild.className = "bi bi-pause-fill"; } else { a.pause(); btn.firstChild.className = "bi bi-play-fill"; }
    });
    return w;
  }

  function composerState() { var has = $("msgText").value.trim().length > 0; $("sendBtn").hidden = !has; $("mic").hidden = has; }
  $("msgText").addEventListener("input", composerState);
  $("composer").addEventListener("submit", function (e) {
    e.preventDefault();
    var text = $("msgText").value.trim(); if (!text || !openWith) return;
    $("msgText").value = ""; composerState();
    sendMsg({ to: openWith, text: text });
  });
  $("attach").addEventListener("change", function () {
    var f = this.files[0]; this.value = ""; if (!f || !openWith) return;
    if (f.size > (me.max_file_mb || 16) * 1048576) { toast("That file is bigger than " + me.max_file_mb + " MB."); return; }
    var fd = new FormData(); fd.append("to", openWith); fd.append("file", f, f.name);
    toast("Sending…", 1200);
    sendMsg(fd);
  });
  function sendMsg(body) {
    return api("send", { body: body }).then(function () { loadThread(true); }).catch(function (x) { toast(x.message, 4000); });
  }

  // voice notes: hold the mic button (or tap to start, tap again to send on devices without long-press)
  var rec = null, recChunks = [], recT0 = 0, recTick = null, recCancel = false;
  function pickType() {
    var t = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"];
    for (var i = 0; i < t.length; i++) if (window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t[i])) return t[i];
    return "";
  }
  function recStart() {
    if (rec || !openWith) return;
    if (!navigator.mediaDevices || !window.MediaRecorder) { toast(window.isSecureContext ? "This browser can't record." : "Open the secure address to record voice notes."); return; }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var type = pickType();
      rec = new MediaRecorder(stream, type ? { mimeType: type, audioBitsPerSecond: 24000 } : undefined);
      recChunks = []; recCancel = false; recT0 = Date.now();
      rec.ondataavailable = function (e) { if (e.data.size) recChunks.push(e.data); };
      rec.onstop = function () {
        stream.getTracks().forEach(function (t) { t.stop(); });
        var secs = Math.round((Date.now() - recT0) / 1000), r = rec; rec = null;
        $("recBar").hidden = true; $("mic").classList.remove("rec"); clearInterval(recTick);
        if (recCancel || secs < 1) { if (!recCancel) toast("Hold the button to record."); return; }
        var blob = new Blob(recChunks, { type: r.mimeType || "audio/webm" });
        var ext = (r.mimeType || "").indexOf("mp4") >= 0 ? ".m4a" : (r.mimeType || "").indexOf("ogg") >= 0 ? ".ogg" : ".webm";
        var fd = new FormData(); fd.append("to", openWith); fd.append("kind", "voice"); fd.append("seconds", secs);
        fd.append("file", blob, "voice" + ext);
        sendMsg(fd);
      };
      rec.start();
      $("mic").classList.add("rec"); $("recBar").hidden = false;
      recTick = setInterval(function () { $("recTime").textContent = mmss((Date.now() - recT0) / 1000); }, 250);
    }).catch(function () { toast("Allow the microphone to record voice notes."); });
  }
  function recStop(cancel) { if (rec && rec.state === "recording") { recCancel = !!cancel; rec.stop(); } }
  var mic = $("mic"), downAt = 0;
  mic.addEventListener("pointerdown", function (e) { e.preventDefault(); downAt = Date.now(); if (rec) { recStop(false); return; } recStart(); });
  mic.addEventListener("pointerup", function () { if (rec && Date.now() - downAt > 400) recStop(false); });
  mic.addEventListener("pointerleave", function (e) { if (rec && e.pressure === 0 && Date.now() - downAt > 400) recStop(true); });

  // ---------------------------------------------------------------- new chat / directory / profile
  function sheet(build) { var b = $("sheetBody"); b.textContent = ""; build(b); $("sheet").hidden = false; }
  function closeSheet() { $("sheet").hidden = true; }
  $("sheet").addEventListener("click", function (e) { if (e.target === this) closeSheet(); });

  $("newChat").addEventListener("click", function () {
    sheet(function (b) {
      b.appendChild(el("h3", "", "New chat"));
      var q = el("input"); q.placeholder = "Number or name"; q.setAttribute("aria-label", "Number or name"); b.appendChild(q);
      var list = el("div"); b.appendChild(list);
      var go = el("button", "btn primary wide", "Write"); b.appendChild(go);
      function search() {
        api("directory?q=" + encodeURIComponent(q.value.trim())).then(function (j) {
          list.textContent = "";
          j.people.forEach(function (p) {
            var r = el("button", "row"); var av = el("span", "av"); avatar(av, p.name, p.number); r.appendChild(av);
            var t = el("span", "t"); t.appendChild(el("b", "", p.name)); t.appendChild(el("small", "", p.number + (p.kind === "staff" ? " · staff" : p.kind === "phone" ? " · desk phone" : ""))); r.appendChild(t);
            var c = el("button", "icon"); c.appendChild(icon("telephone")); c.setAttribute("aria-label", "Call " + p.name);
            c.addEventListener("click", function (e) { e.stopPropagation(); closeSheet(); call(p.number, p.name); }); r.appendChild(c);
            r.addEventListener("click", function () { closeSheet(); openChat(p.number, p.name); });
            list.appendChild(r);
          });
          if (j.sites && j.sites.length) list.appendChild(el("p", "muted", "Partner sites: " + j.sites.map(function (s) { return s.site + " " + s.name; }).join(", ") + " — dial the site code first."));
        }).catch(function () {});
      }
      var tmr; q.addEventListener("input", function () { clearTimeout(tmr); tmr = setTimeout(search, 250); });
      go.addEventListener("click", function () { var n = q.value.replace(/[^\d+]/g, ""); if (n) { closeSheet(); openChat(n); } });
      search(); setTimeout(function () { q.focus(); }, 50);
    });
  });

  $("meBtn").addEventListener("click", function () {
    sheet(function (b) {
      b.appendChild(el("h3", "", "You"));
      b.appendChild(el("div", "muted", "Your number"));
      b.appendChild(el("div", "bignum", me.number));
      b.appendChild(el("p", "muted", "From partner sites: " + SITE + " " + me.number));
      var share = el("button", "btn wide", "Share my number"); share.style.background = "#f0f2f5";
      share.addEventListener("click", function () {
        var txt = "Call or message me on EHS Talk: " + me.number + " (other sites: " + SITE + " " + me.number + ")";
        if (navigator.share) navigator.share({ text: txt }).catch(function () {}); else { navigator.clipboard && navigator.clipboard.writeText(txt); toast("Copied."); }
      });
      b.appendChild(share);
      var nm = el("input"); nm.value = me.name; nm.maxLength = 60; nm.setAttribute("aria-label", "Your name");
      b.appendChild(el("p", "muted", "Your name")); b.appendChild(nm);
      var o = el("label", "opt"); var cb = el("input"); cb.type = "checkbox"; cb.checked = me.discoverable;
      o.appendChild(cb); o.appendChild(document.createTextNode(" People can find me by name")); b.appendChild(o);
      var save = el("button", "btn primary wide", "Save");
      save.addEventListener("click", function () {
        api("me", { body: { name: nm.value, discoverable: cb.checked } }).then(function (j) { closeSheet(); start(j.me); toast("Saved."); })
          .catch(function (x) { toast(x.message); });
      });
      b.appendChild(save);
      var test = el("button", "btn wide", "Test my sound (" + ECHO + ")"); test.style.background = "#f0f2f5";
      test.addEventListener("click", function () { closeSheet(); call(ECHO, "Sound test"); }); b.appendChild(test);
      var out = el("button", "btn wide", "Sign out"); out.style.color = "#d93a4a"; out.style.background = "transparent";
      out.addEventListener("click", function () { closeSheet(); signOut(); }); b.appendChild(out);
    });
  });

  // ---------------------------------------------------------------- tabs, keypad, calls list
  document.querySelectorAll(".tabs button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll(".tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      ["chats", "calls", "keypad"].forEach(function (p) { $("pane-" + p).hidden = p !== b.dataset.tab; });
      if (b.dataset.tab === "calls") loadCalls();
    });
  });
  document.querySelectorAll(".keys [data-k]").forEach(function (b) {
    b.addEventListener("click", function () { $("dialNum").value += b.dataset.k; });
  });
  $("dialBack").addEventListener("click", function () { var v = $("dialNum").value; $("dialNum").value = v.slice(0, -1); });
  $("dialCall").addEventListener("click", function () { call($("dialNum").value); });
  $("dialMsg").addEventListener("click", function () { var n = $("dialNum").value.replace(/[^\d+]/g, ""); if (n) openChat(n); });

  function loadCalls() {
    return api("calls").then(function (j) {
      var list = $("callList"); list.textContent = "";
      $("callEmpty").hidden = j.calls.length > 0;
      j.calls.forEach(function (c) {
        var r = el("div", "row call-row"); var av = el("span", "av"); var nm = c.name || label(c["with"]);
        avatar(av, nm, c["with"]); r.appendChild(av);
        var t = el("span", "t"); t.appendChild(el("b", "", nm || pretty(c["with"])));
        var s = el("small"); var missed = !c.out && c.status !== "answered";
        var ic = icon(c.out ? "arrow-up-right" : "arrow-down-left"); if (missed) ic.classList.add("missed");
        s.appendChild(ic); s.appendChild(document.createTextNode(" " + when(c.at) + (c.status === "answered" ? " · " + mmss(c.seconds) : " · " + c.status)));
        t.appendChild(s); r.appendChild(t);
        var cb = el("button", "icon"); cb.appendChild(icon("telephone")); cb.setAttribute("aria-label", "Call back");
        cb.addEventListener("click", function () { call(c["with"], nm); }); r.appendChild(cb);
        list.appendChild(r);
      });
    }).catch(function () {});
  }

  // ---------------------------------------------------------------- new things
  function poll() {
    if (!token) return;
    api("poll?since=" + since).then(function (j) {
      since = j.now;
      if (!j.news) return;
      var before = {}; chats.forEach(function (c) { before[c.with] = c.unread; });
      chats = j.chats; renderChats();
      chats.forEach(function (c) {
        if (c.unread > (before[c.with] || 0) && c.with !== openWith) notify(c.name || pretty(c.with), c.last.kind === "voice" ? "🎤 Voice note" : c.last.text, "msg-" + c.with);
      });
      if (openWith) loadThread(false);
    }).catch(function () {});
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });

  // read-only peek for support staff and tests: is sound flowing in this call?
  window.EHSTalk = { callStats: function () {
    if (!session || !session.connection) return Promise.resolve(null);
    return session.connection.getStats().then(function (r) { var o = { rx: 0, tx: 0 };
      r.forEach(function (x) { if (x.type === "inbound-rtp" && x.kind === "audio") o.rx += x.bytesReceived || 0;
        if (x.type === "outbound-rtp" && x.kind === "audio") o.tx += x.bytesSent || 0; }); return o; });
  } };

  // ---------------------------------------------------------------- go
  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/talk/app/sw.js", { scope: "/talk/app/" }).catch(function () {});
  try { token = localStorage.getItem(TOKEN_KEY); } catch (x) { token = null; }
  if (token) api("me").then(function (j) { start(j.me); }).catch(function () { token = null; show("signin"); });
  else show("signin");
})();
