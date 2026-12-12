/* EasyHotSpot CCTV — shared pieces: API, dialogs, the live player (MSE / WebRTC through go2rtc, pictures as a
   fallback), camera tiles, the alarm watcher and the page bar.  No dependencies beyond Bootstrap and ehs.js. */
(function () {
  "use strict";
  const C = (window.EHC = window.EHC || {});
  const API = "/api/v1/cctv/";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  Object.assign(C, { $, $$, esc, API });

  // ------------------------------------------------------------------ API
  C.csrf = () => (window.EHS && EHS.csrf && EHS.csrf()) || (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] ||
    ($("input[name=csrfmiddlewaretoken]") || {}).value || "";
  C.req = async function (method, path, body, form) {
    const opt = { method, headers: { "X-CSRFToken": C.csrf(), Accept: "application/json" }, credentials: "same-origin" };
    if (form) opt.body = form;
    else if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    let r;
    try { r = await fetch(path.startsWith("/") ? path : API + path, opt); } catch (e) { throw new Error("The box cannot be reached."); }
    let j = {};
    try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) { const err = new Error(j.error || j.detail || `The box answered ${r.status}.`); err.status = r.status; throw err; }
    if (method !== "GET") (C._edits || []).forEach((el) => (el.__edited = false));   // saved: live updates may resume
    return j;
  };
  C.get = (p) => C.req("GET", p);
  C.post = (p, b) => C.req("POST", p, b || {});
  C.del = (p) => C.req("DELETE", p);
  let meP = null;
  C.me = () => (meP = meP || C.get("me"));
  /* live pages: `el` morphs in place on every redraw (EHS.paintable) and fn() runs within seconds of a change on the
     box (EHS.live.watch), never while someone is typing in the page or has a dialog open */
  C.busy = (root) => {
    const a = document.activeElement;
    return !!document.querySelector(".modal.show") || !!(root && root.__edited) ||
      !!(a && root && root.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.type !== "checkbox");
  };
  C.live = (root, fn, opt) => {
    opt = Object.assign({ id: "cctv-page", every: 30, gap: 3, topics: "cctv" }, opt);
    if (!(window.EHS && EHS.live && EHS.live.watch)) return null;
    EHS.paintable(opt.paint || root);
    if (opt.edits && root && !root.__editWatch) {        // forms in the page: hold refreshes once something is changed
      root.__editWatch = true; (C._edits = C._edits || []).push(root);
      root.addEventListener("input", () => (root.__edited = true));
      root.addEventListener("change", (e) => { if (e.target.matches("input:not([type=checkbox]):not([type=radio]), textarea, select")) root.__edited = true; });
    }
    const skip = opt.skip;
    return EHS.live.watch(opt.topics, fn, Object.assign({}, opt, { skip: () => C.busy(root) || !!(skip && skip()) }));
  };

  // ------------------------------------------------------------------ formatting
  C.size = function (b) {
    b = +b || 0; if (b < 1024) return b + " B";
    const u = ["KB", "MB", "GB", "TB", "PB"]; let i = -1;
    do { b /= 1024; i++; } while (b >= 1024 && i < u.length - 1);
    return (b >= 100 ? b.toFixed(0) : b >= 10 ? b.toFixed(1) : b.toFixed(2)) + " " + u[i];
  };
  C.time = (d, sec) => new Date(d).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: sec === false ? undefined : "2-digit" });
  C.date = (d) => new Date(d).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  C.when = (d) => { const x = new Date(d), now = new Date();
    return (x.toDateString() === now.toDateString() ? "Today" : C.date(x)) + " " + C.time(x); };
  C.ago = function (iso) {
    if (!iso) return ""; const s = (Date.now() - new Date(iso)) / 1000;
    if (s < 45) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago"; if (s < 86400) return Math.round(s / 3600) + " h ago";
    return C.when(iso);
  };
  C.dur = (s) => { s = Math.max(0, Math.round(+s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
  C.localInput = (d) => { const x = new Date(d); x.setMinutes(x.getMinutes() - x.getTimezoneOffset()); return x.toISOString().slice(0, 16); };
  C.COLORS = { black: "#1b1b1b", white: "#f4f4f4", gray: "#8c8c8c", red: "#d01f2a", orange: "#ef7d1a", yellow: "#f2cf1d", green: "#2f9a3a",
    blue: "#1f5fd0", purple: "#7b3fb5", pink: "#ec6fae", brown: "#7a4b23" };
  C.KIND_ICON = { motion: "bi-activity", person: "bi-person-walking", vehicle: "bi-car-front", animal: "bi-github", line: "bi-sign-stop",
    loiter: "bi-hourglass-split", zone: "bi-bounding-box", tamper: "bi-eye-slash", sound: "bi-volume-up", offline: "bi-camera-video-off",
    online: "bi-camera-video", bookmark: "bi-bookmark-star", manual: "bi-megaphone" };
  C.KIND_ICON.animal = "bi-bug";
  C.MODE = { disarmed: ["bi-shield", "Disarmed", "Cameras record, nothing alarms"], home: ["bi-house-lock", "Home", "Only the cameras marked for Home alarm"],
    away: ["bi-shield-lock-fill", "Away", "Every armed camera alarms"], night: ["bi-moon-stars-fill", "Night", "The night cameras alarm"] };

  // ------------------------------------------------------------------ toasts and dialogs
  C.toast = function (msg, kind) {
    let box = $("#ccToasts");
    if (!box) { box = document.createElement("div"); box.id = "ccToasts"; box.className = "toast-container position-fixed bottom-0 start-50 translate-middle-x p-3"; box.style.zIndex = 3000; document.body.appendChild(box); }
    const t = document.createElement("div");
    t.className = `toast align-items-center text-bg-${kind === "error" ? "danger" : "dark"} border-0 show`;
    t.innerHTML = `<div class="d-flex"><div class="toast-body">${esc(msg)}</div><button class="btn-close btn-close-white me-2 m-auto"></button></div>`;
    t.querySelector("button").onclick = () => t.remove();
    box.appendChild(t); setTimeout(() => t.remove(), kind === "error" ? 7000 : 3500);
  };
  C.fail = (e) => C.toast(e.message || String(e), "error");
  C.modal = function ({ title, body, ok = "OK", cancel = "Cancel", danger, size, onOk, onShow, onHide }) {
    const el = document.createElement("div");
    el.className = "modal fade"; el.tabIndex = -1;
    el.innerHTML = `<div class="modal-dialog modal-dialog-centered modal-dialog-scrollable ${size ? "modal-" + size : ""}"><div class="modal-content" style="border-radius:18px">
      <div class="modal-header"><h5 class="modal-title">${title}</h5><button class="btn-close" data-bs-dismiss="modal"></button></div>
      <div class="modal-body">${body}</div>
      ${ok || cancel ? `<div class="modal-footer">${cancel ? `<button class="btn btn-light" data-bs-dismiss="modal">${cancel}</button>` : ""}
      ${ok ? `<button class="btn ${danger ? "btn-danger" : "btn-primary"}" data-ok>${ok}</button>` : ""}</div>` : ""}</div></div>`;
    document.body.appendChild(el);
    const m = new bootstrap.Modal(el);
    el.addEventListener("hidden.bs.modal", () => { onHide && onHide(el); el.remove(); });
    const okb = el.querySelector("[data-ok]");
    if (okb) okb.onclick = async () => {
      if (!onOk) return m.hide();
      okb.disabled = true;
      try { if ((await onOk(el)) !== false) m.hide(); } catch (e) { C.fail(e); } finally { okb.disabled = false; }
    };
    el.addEventListener("shown.bs.modal", () => onShow && onShow(el));
    m.show();
    return { el, close: () => m.hide() };
  };
  C.confirm = (title, text, ok, danger) => new Promise((res) => {
    let done = false;
    const d = C.modal({ title, body: `<p class="mb-0">${text}</p>`, ok: ok || "Yes", danger, onOk: () => { done = true; res(true); } });
    d.el.addEventListener("hidden.bs.modal", () => { if (!done) res(false); });
  });
  C.val = (el, name) => { const x = el.querySelector(`[name="${name}"]`); return !x ? undefined : x.type === "checkbox" ? x.checked : x.value; };

  // ------------------------------------------------------------------ live player
  const MSE_CODECS = ["avc1.640029", "avc1.64002A", "avc1.640033", "hvc1.1.6.L153.B0", "mp4a.40.2", "mp4a.40.5", "flac", "opus"];
  function MS() { return window.ManagedMediaSource || window.MediaSource; }
  function codecs() { const M = MS(); return MSE_CODECS.filter((c) => M && M.isTypeSupported(`video/mp4; codecs="${c}"`)).join(); }
  function wsUrl(stream) { return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/cctv/rtc/api/ws?src=${encodeURIComponent(stream)}`; }

  class LivePlayer {
    constructor(box, cam, opt = {}) {
      this.box = box; this.cam = cam; this.opt = Object.assign({ sub: true, mode: "auto", muted: true, fps: 1 }, opt);
      this.stopped = false; this.kind = "";
    }
    stream() { return this.opt.sub ? this.cam.stream_sub : this.cam.stream; }
    async start() {
      this.stop(true); this.stopped = false;
      const me = await C.me().catch(() => ({ engine: {} }));
      const eng = (me.engine || {}).running;
      const mode = this.opt.mode === "auto" ? (eng ? (this.opt.talk ? "webrtc" : "mse") : "snapshot") : this.opt.mode;
      if (mode === "snapshot" || !eng || (mode === "mse" && !MS())) return this.snapshot();
      return mode === "webrtc" ? this.webrtc() : this.mse();
    }
    video() {
      const v = document.createElement("video");
      v.autoplay = true; v.muted = this.opt.muted; v.playsInline = true; v.disablePictureInPicture = false;
      this.box.replaceChildren(v); this.el = v; return v;
    }
    fallback(why) {
      if (this.stopped) return;
      this.stop(true); this.stopped = false;
      this.why = why; this.snapshot();
    }
    watchdog(ms) {
      clearTimeout(this.wd);
      this.wd = setTimeout(() => { if (!this.gotData) this.fallback("no video from the engine"); }, ms || 7000);
    }
    mse() {
      this.kind = "mse"; this.gotData = false;
      const v = this.video(), M = MS(), ms = new M();
      if (window.ManagedMediaSource && M === window.ManagedMediaSource) { v.disableRemotePlayback = true; v.srcObject = ms; }
      else v.src = URL.createObjectURL(ms);
      const ws = (this.ws = new WebSocket(wsUrl(this.stream())));
      ws.binaryType = "arraybuffer";
      let sb = null, queue = [];
      const pump = () => {
        if (!sb || sb.updating || !queue.length) return;
        try { sb.appendBuffer(queue.shift()); } catch (e) { queue = []; }
      };
      ms.addEventListener("sourceopen", () => {
        const go = () => ws.send(JSON.stringify({ type: "mse", value: codecs() }));
        if (ws.readyState === 1) go(); else ws.addEventListener("open", go);
      }, { once: true });
      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          const msg = JSON.parse(ev.data);
          if (msg.type === "mse" && !sb) {
            try { sb = ms.addSourceBuffer(msg.value); sb.mode = "segments"; } catch (e) { return this.fallback("this browser cannot play the stream"); }
            sb.addEventListener("updateend", () => {
              if (queue.length) return pump();
              if (sb.buffered.length) {
                const end = sb.buffered.end(sb.buffered.length - 1), start = sb.buffered.start(0);
                if (end - start > 20 && !sb.updating) { try { sb.remove(start, end - 10); } catch (e) { /* busy */ } }
                if (v.currentTime < start || end - v.currentTime > 2.5) v.currentTime = Math.max(start, end - 0.4);
                const gap = end - v.currentTime; v.playbackRate = gap > 1 ? 1.1 : 1;
              }
            });
            this.label = msg.value;
          } else if (msg.type === "error") this.fallback(msg.value);
          return;
        }
        this.gotData = true; queue.push(ev.data); pump();
        if (v.paused) v.play().catch(() => { v.muted = true; v.play().catch(() => {}); });
      };
      ws.onclose = () => { if (!this.stopped) { this.retry = setTimeout(() => this.start(), 3000); } };
      ws.onerror = () => this.fallback("the streaming engine cannot be reached");
      this.watchdog(8000);
    }
    async webrtc() {
      this.kind = "webrtc"; this.gotData = false;
      const v = this.video();
      const pc = (this.pc = new RTCPeerConnection({ bundlePolicy: "max-bundle", iceServers: [] }));
      const stream = new MediaStream();
      pc.ontrack = (e) => { stream.addTrack(e.track); v.srcObject = stream; this.gotData = true; v.play().catch(() => {}); };
      pc.addTransceiver("video", { direction: "recvonly" });
      if (this.opt.talk && navigator.mediaDevices) {
        try { const mic = (this.mic = await navigator.mediaDevices.getUserMedia({ audio: true }));
          pc.addTransceiver(mic.getAudioTracks()[0], { direction: "sendrecv" }); }
        catch (e) { C.toast("The microphone is not allowed in this browser", "error"); pc.addTransceiver("audio", { direction: "recvonly" }); }
      } else pc.addTransceiver("audio", { direction: "recvonly" });
      const ws = (this.ws = new WebSocket(wsUrl(this.stream())));
      pc.onicecandidate = (e) => { if (e.candidate && ws.readyState === 1) ws.send(JSON.stringify({ type: "webrtc/candidate", value: e.candidate.candidate })); };
      ws.onopen = async () => {
        const offer = await pc.createOffer(); await pc.setLocalDescription(offer);
        ws.send(JSON.stringify({ type: "webrtc/offer", value: pc.localDescription.sdp }));
      };
      ws.onmessage = async (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "webrtc/answer") await pc.setRemoteDescription({ type: "answer", sdp: msg.value });
        else if (msg.type === "webrtc/candidate") { try { await pc.addIceCandidate({ candidate: msg.value, sdpMid: "0" }); } catch (e) { /* late */ } }
        else if (msg.type === "error") this.fallback(msg.value);
      };
      pc.onconnectionstatechange = () => { if (pc.connectionState === "failed" && !this.stopped) { this.opt.mode = "mse"; this.start(); } };
      this.watchdog(9000);
    }
    snapshot() {
      this.kind = "snapshot";
      const img = document.createElement("img"); img.alt = ""; img.draggable = false; img.style.visibility = "hidden";
      this.box.replaceChildren(img); this.el = img;
      const every = this.opt.big ? 600 : 1200;
      const tick = () => {
        if (this.stopped) return;
        const n = new Image();
        n.onload = () => { if (!this.stopped) { img.src = n.src; img.style.visibility = ""; this.gotData = true; this.box.dispatchEvent(new Event("cc-frame")); } this.t = setTimeout(tick, every); };
        n.onerror = () => { this.t = setTimeout(tick, this.cam.status === "offline" ? 15000 : 4000); this.box.dispatchEvent(new Event("cc-noframe")); };
        n.src = `${API}cameras/${this.cam.id}/snapshot.jpg?size=${this.opt.big ? "big" : "small"}&_=${Date.now()}`;
      };
      tick();
    }
    stop(keep) {
      this.stopped = true;
      clearTimeout(this.t); clearTimeout(this.wd); clearTimeout(this.retry);
      if (this.ws) { try { this.ws.onclose = null; this.ws.close(); } catch (e) { /* closed */ } this.ws = null; }
      if (this.pc) { try { this.pc.close(); } catch (e) { /* closed */ } this.pc = null; }
      if (this.mic) { this.mic.getTracks().forEach((t) => t.stop()); this.mic = null; }
      if (this.el && this.el.tagName === "VIDEO") { try { this.el.pause(); this.el.removeAttribute("src"); this.el.srcObject = null; this.el.load(); } catch (e) { /* gone */ } }
      if (!keep) this.box.replaceChildren();
    }
  }
  C.LivePlayer = LivePlayer;

  // ------------------------------------------------------------------ a camera tile
  C.privacySvg = (polys) => !polys || !polys.length ? "" :
    `<svg viewBox="0 0 1 1" preserveAspectRatio="none">${polys.map((p) => `<polygon points="${p.map((q) => q.join(",")).join(" ")}" fill="#000"/>`).join("")}</svg>`;

  C.tile = function (cam, opt = {}) {
    const t = document.createElement("div");
    t.className = "cc-tile" + (opt.fill ? " cc-fill" : ""); t.dataset.cam = cam.id;
    t.innerHTML = `<div class="cc-media"></div><div class="cc-over">${C.privacySvg(cam.privacy)}</div><svg class="cc-boxes" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:1" viewBox="0 0 1 1" preserveAspectRatio="none"></svg>
      <div class="cc-cap"><span class="cc-dot ${esc(cam.status)}"></span><b>${esc(cam.name)}</b>
        <span class="ic">${cam.recording ? '<span class="cc-rec">REC</span>' : ""}${cam.armed ? '<i class="bi bi-shield-fill-check text-danger" title="Armed"></i>' : ""}
        ${cam.night_state === "night" ? '<i class="bi bi-moon-stars" title="Night vision on"></i>' : ""}${cam.audio ? '<i class="bi bi-mic" title="Sound"></i>' : ""}</span></div>
      <div class="cc-motionbar"></div>
      <div class="cc-msg" ${cam.status === "offline" ? "" : 'style="display:none"'}><div><i class="bi bi-camera-video-off"></i>${esc(cam.note || "Camera offline")}</div></div>
      <div class="cc-actions">${(opt.actions || ["full", "snap", "replay", "bookmark"]).map((a) => ({
        full: `<button data-a="full" title="Large"><i class="bi bi-arrows-fullscreen"></i></button>`,
        snap: `<button data-a="snap" title="Save a picture"><i class="bi bi-camera"></i></button>`,
        replay: `<button data-a="replay" title="Play the last 30 seconds"><i class="bi bi-skip-backward"></i></button>`,
        bookmark: `<button data-a="bookmark" title="Bookmark this moment"><i class="bi bi-bookmark-plus"></i></button>`,
        ptz: cam.caps && cam.caps.ptz ? `<button data-a="ptz" title="Pan / tilt / zoom"><i class="bi bi-joystick"></i></button>` : "",
        talk: cam.caps && cam.caps.audio_out ? `<button data-a="talk" title="Talk through the camera"><i class="bi bi-mic-fill"></i></button>` : "",
        light: cam.caps && cam.caps.light ? `<button data-a="light" title="Light"><i class="bi bi-lightbulb"></i></button>` : "",
        siren: cam.caps && cam.caps.siren ? `<button data-a="siren" title="Siren"><i class="bi bi-megaphone"></i></button>` : "",
        sound: cam.audio ? `<button data-a="sound" title="Sound on / off"><i class="bi bi-volume-mute"></i></button>` : "",
      })[a] || "").join("")}</div>`;
    const media = t.querySelector(".cc-media");
    const p = new LivePlayer(media, cam, { sub: opt.sub !== false, mode: opt.mode || "auto", big: opt.big });
    t.player = p;
    if (cam.status !== "disabled") p.start();
    else t.querySelector(".cc-msg").style.display = "", t.querySelector(".cc-msg div").innerHTML = '<i class="bi bi-pause-circle"></i>Turned off';
    media.addEventListener("cc-frame", () => { t.querySelector(".cc-msg").style.display = "none"; });
    // digital zoom: wheel to zoom, drag to move
    let z = 1, ox = 0, oy = 0;
    const apply = () => { const el = media.firstElementChild; if (el) el.style.transform = `translate(${ox}px,${oy}px) scale(${z})`; };
    t.addEventListener("wheel", (e) => {
      if (!opt.zoom) return; e.preventDefault();
      const r = t.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top, nz = Math.max(1, Math.min(8, z * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
      ox = mx - (mx - ox) * nz / z; oy = my - (my - oy) * nz / z; z = nz; if (z === 1) ox = oy = 0; apply();
    }, { passive: false });
    let drag = null;
    t.addEventListener("pointerdown", (e) => { if (opt.zoom && z > 1 && !e.target.closest("button")) { drag = [e.clientX - ox, e.clientY - oy]; t.setPointerCapture(e.pointerId); } });
    t.addEventListener("pointermove", (e) => { if (drag) { ox = e.clientX - drag[0]; oy = e.clientY - drag[1]; apply(); } });
    t.addEventListener("pointerup", () => (drag = null));
    t.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-a]"); if (!b) return; e.stopPropagation();
      C.tileAction(b.dataset.a, cam, t, b, opt);
    });
    return t;
  };

  C.tileAction = async function (a, cam, t, b, opt) {
    try {
      if (a === "full") return (opt.onFull || C.bigView)(cam);
      if (a === "snap") {
        const r = await fetch(`${API}cameras/${cam.id}/snapshot.jpg?size=big&_=${Date.now()}`);
        if (!r.ok) throw new Error("No picture right now");
        const url = URL.createObjectURL(await r.blob()), x = document.createElement("a");
        x.href = url; x.download = `${cam.name}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.jpg`; x.click();
        return setTimeout(() => URL.revokeObjectURL(url), 2000);
      }
      if (a === "replay") return (location.href = `/cctv/playback/?cameras=${cam.id}&t=${Date.now() - 30000}`);
      if (a === "bookmark") { await C.post(`cameras/${cam.id}/action`, { action: "bookmark", note: "Bookmark" }); return C.toast("Bookmarked — find it in Events"); }
      if (a === "sound") { const v = t.querySelector("video"); if (v) { v.muted = !v.muted; b.innerHTML = `<i class="bi bi-volume-${v.muted ? "mute" : "up"}"></i>`; } return; }
      if (a === "talk") {
        const on = !b.classList.contains("on"); b.classList.toggle("on", on);
        t.player.opt.talk = on; t.player.opt.mode = on ? "webrtc" : "auto"; t.player.opt.muted = !on; return t.player.start();
      }
      if (a === "light" || a === "siren") {
        const on = !b.classList.contains("on");
        if (a === "siren" && on && !(await C.confirm("Sound the siren?", `The siren of <b>${esc(cam.name)}</b> sounds now.`, "Sound it", true))) return;
        await C.post(`cameras/${cam.id}/action`, { action: a, on }); b.classList.toggle("on", on); return;
      }
      if (a === "ptz") {
        let pad = t.querySelector(".cc-ptz");
        if (pad) return pad.remove();
        pad = document.createElement("div"); pad.className = "cc-ptz";
        const D = [["", 0, 0], ["bi-arrow-up", 0, 0.5], ["bi-zoom-in", 0, 0, 0.5], ["bi-arrow-left", -0.5, 0], ["bi-dot", 0, 0], ["bi-arrow-right", 0.5, 0], ["", 0, 0], ["bi-arrow-down", 0, -0.5], ["bi-zoom-out", 0, 0, -0.5]];
        pad.innerHTML = D.map((d, i) => d[0] ? `<button data-i="${i}"><i class="bi ${d[0]}"></i></button>` : "<span></span>").join("");
        $$("button", pad).forEach((x) => {
          const d = D[+x.dataset.i];
          if (d[0] === "bi-dot") { x.onclick = () => C.presets(cam); return; }
          const go = (e) => { e.preventDefault(); C.post(`cameras/${cam.id}/action`, { action: "ptz", op: "move", x: d[1], y: d[2], zoom: d[3] || 0 }).catch(C.fail); };
          const stop = () => C.post(`cameras/${cam.id}/action`, { action: "ptz", op: "stop" }).catch(() => {});
          x.addEventListener("pointerdown", go); x.addEventListener("pointerup", stop); x.addEventListener("pointerleave", (e) => { if (e.buttons) stop(); });
        });
        t.appendChild(pad); t.classList.add("pinned");
      }
    } catch (e) { C.fail(e); }
  };

  C.presets = async function (cam) {
    let r; try { r = await C.post(`cameras/${cam.id}/action`, { action: "ptz", op: "presets" }); } catch (e) { return C.fail(e); }
    const d = C.modal({ title: `Positions of ${esc(cam.name)}`, ok: null, cancel: "Close", body: `<div class="d-flex flex-wrap gap-2 mb-3">${(r.presets || []).map((p) =>
      `<button class="btn btn-light" data-p="${esc(p.token)}"><i class="bi bi-crosshair"></i> ${esc(p.name)}</button>`).join("") || '<span class="text-muted small">No saved positions yet.</span>'}</div>
      <div class="input-group"><input class="form-control" placeholder="Name of this position (e.g. Gate)"><button class="btn btn-primary" data-save>Save where it looks now</button></div>` });
    $$("[data-p]", d.el).forEach((b) => (b.onclick = () => C.post(`cameras/${cam.id}/action`, { action: "ptz", op: "goto", preset: b.dataset.p }).catch(C.fail)));
    $("[data-save]", d.el).onclick = async () => { try { await C.post(`cameras/${cam.id}/action`, { action: "ptz", op: "save", name: $("input", d.el).value || "Position" }); d.close(); C.toast("Saved"); } catch (e) { C.fail(e); } };
  };

  C.bigView = function (cam) {
    const d = C.modal({ title: `<span class="cc-dot ${esc(cam.status)} d-inline-block me-2"></span>${esc(cam.name)}`, size: "xl", ok: null, cancel: null,
      body: `<div id="bigTile"></div><div class="d-flex gap-2 mt-2 small text-muted flex-wrap"><span><i class="bi bi-mouse"></i> Scroll to zoom, drag to move</span>
        <a class="ms-auto" href="/cctv/playback/?cameras=${cam.id}">Playback</a><a href="/cctv/events/?cameras=${cam.id}">Events</a></div>`,
      onHide: () => tl.player.stop() });
    const tl = C.tile(cam, { sub: false, big: true, zoom: true, actions: ["snap", "replay", "bookmark", "ptz", "talk", "light", "siren", "sound"] });
    tl.classList.add("pinned");
    $("#bigTile", d.el).appendChild(tl);
  };

  // ------------------------------------------------------------------ the page bar and the alarm watcher
  const TABS = [["/cctv/", "bi-camera-video", "Live"], ["/cctv/playback/", "bi-collection-play", "Playback"], ["/cctv/events/", "bi-search", "Events & search"],
    ["/cctv/plans/", "bi-map", "Floor plans"], ["/cctv/studio/", "bi-film", "Evidence"], ["/cctv/alarms/", "bi-shield-exclamation", "Arming"]];
  const ADMIN_TABS = [["/cctv/cameras/", "bi-webcam", "Cameras"], ["/cctv/storage/", "bi-device-hdd", "Storage"], ["/cctv/settings/", "bi-sliders", "Settings"]];
  C.bar = async function (root) {
    const me = await C.me().catch(() => null);
    if (!me) return;
    const tabs = TABS.concat(me.admin ? ADMIN_TABS : []);
    const path = location.pathname;
    const cur = tabs.slice().sort((a, b) => b[0].length - a[0].length).find((t) => path.startsWith(t[0]));
    root.innerHTML = `<div class="cc-tabs">${tabs.map((t) => `<a href="${t[0]}" class="${cur && cur[0] === t[0] ? "on" : ""}"><i class="bi ${t[1]}"></i><span class="d-none d-xl-inline">${t[2]}</span></a>`).join("")}</div>
      <a class="cc-arm" href="/cctv/alarms/" id="ccArm"><span>CCTV</span><span class="m"></span><span class="n d-none"></span></a>
      ${me.engine && !me.engine.nvr ? `<span class="badge text-bg-warning" title="The recorder service (ehs-nvr) does not answer. Press Apply, or check System › Box health."><i class="bi bi-exclamation-triangle"></i> Recorder not running</span>` : ""}`;
    C.paintMode(me.mode);
  };
  C.paintMode = function (mode, open) {
    const a = $("#ccArm"); if (!a) return;
    a.classList.toggle("armed", mode !== "disarmed");
    $(".m", a).innerHTML = `<i class="bi ${C.MODE[mode][0]}"></i> ${C.MODE[mode][1]}`;
    if (open !== undefined) { const n = $(".n", a); n.textContent = open; n.classList.toggle("d-none", !open); }
  };

  let since = null, audio = null;
  function beep() {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.25, 0.5].forEach((d) => {
        const o = audio.createOscillator(), g = audio.createGain(); o.type = "square"; o.frequency.value = 880 + d * 400;
        g.gain.setValueAtTime(0.0001, audio.currentTime + d); g.gain.exponentialRampToValueAtTime(0.12, audio.currentTime + d + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + d + 0.2);
        o.connect(g).connect(audio.destination); o.start(audio.currentTime + d); o.stop(audio.currentTime + d + 0.22);
      });
    } catch (e) { /* no sound */ }
  }
  C.watchAlarms = async function () {
    const me = await C.me().catch(() => null); if (!me) return;
    since = since || me.now;
    let box = $("#ccAlarms"); if (!box) { box = document.createElement("div"); box.id = "ccAlarms"; document.body.appendChild(box); }
    const tick = async () => {
      if (document.hidden) return setTimeout(tick, 5000);
      try {
        const r = await C.get(`alarms?since=${encodeURIComponent(since)}`);
        since = r.now; C.paintMode(r.mode, r.open);
        for (const e of r.new) C.alarmCard(e, me);
        if (r.new.length && me.sound) beep();
        if (r.new.length) document.dispatchEvent(new CustomEvent("cc-alarm", { detail: r.new }));
      } catch (e) { /* offline for a moment */ }
      setTimeout(tick, 4000);
    };
    setTimeout(tick, 1500);
  };
  C.alarmCard = function (e, me) {
    const box = $("#ccAlarms");
    while (box.children.length >= 3) box.firstElementChild.remove();
    const c = document.createElement("div"); c.className = "cc-alarm";
    c.innerHTML = `<div class="pic"></div><div class="bd"><b><i class="bi ${C.KIND_ICON[e.kind] || "bi-bell"}"></i> ${esc(e.label || e.kind_label)}</b>
      <small>${esc(e.camera_name)} · ${C.time(e.start)}</small></div>
      <div class="ft"><button class="btn btn-sm btn-danger" data-x="ack"><i class="bi bi-check2"></i> Seen</button>
      <a class="btn btn-sm btn-light" href="/cctv/playback/?cameras=${e.camera}&t=${new Date(e.start).getTime() - 5000}">Play back</a>
      <button class="btn btn-sm btn-outline-light ms-auto" data-x="close"><i class="bi bi-x"></i></button></div>`;
    box.appendChild(c);
    const pic = $(".pic", c);
    C.get(`cameras/${e.camera}`).then((r) => {          // the camera comes alive in the card
      const t = C.tile(r.camera, { actions: ["full", "siren", "light"] }); t.style.borderRadius = 0; pic.appendChild(t); c.tile = t;
    }).catch(() => { if (e.snapshot) pic.innerHTML = `<img src="${e.snapshot}">`; });
    const close = () => { if (c.tile) c.tile.player.stop(); c.remove(); };
    $("[data-x=close]", c).onclick = close;
    $("[data-x=ack]", c).onclick = () => (me.can_act ? C.post(`events/${e.id}`, { action: "ack" }) : Promise.resolve()).then(close).catch(C.fail);
    setTimeout(() => c.isConnected && close(), 120000);
  };

  C.start = async function () {
    const bar = $("#ccBar"); if (bar) await C.bar(bar);
    C.watchAlarms();
  };
})();
