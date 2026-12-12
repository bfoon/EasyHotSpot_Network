/* EasyHotSpot Sense — on every page: when an incident opens (a door while armed, smoke, panic, an automation's
   "show the cameras"), the cameras that watch the place come up live in a card, with a sound; critical incidents can
   fill the whole screen.  Doors with a chime ring softly.  Loaded by base.html when the IoT module is on. */
(function () {
  "use strict";
  const me = document.currentScript;
  const D = me ? me.dataset : {};
  const API = "/api/v1/iot/";
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => (document.cookie.match(/ehs_csrf=([^;]+)/) || [])[1] || (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  const get = (p) => fetch(API + p, { credentials: "same-origin", headers: { Accept: "application/json" } }).then((r) => r.ok ? r.json() : Promise.reject(r.status));
  const post = (p, b) => fetch(API + p, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() }, body: JSON.stringify(b || {}) }).then((r) => r.json());

  // cctv.js gives the live tiles (MSE / WebRTC through the box's streaming engine); loaded on demand
  let cctvP = null;
  function cctv() {
    if (window.EHC && window.EHC.tile) return Promise.resolve(window.EHC);
    if (!D.cctv) return Promise.resolve(null);
    if (cctvP) return cctvP;
    cctvP = new Promise((res) => {
      if (D.cctvcss && !document.querySelector(`link[href="${D.cctvcss}"]`)) {
        const l = document.createElement("link"); l.rel = "stylesheet"; l.href = D.cctvcss; document.head.appendChild(l);
      }
      const s = document.createElement("script"); s.src = D.cctvjs; s.onload = () => res(window.EHC || null); s.onerror = () => res(null);
      document.head.appendChild(s);
    });
    return cctvP;
  }
  if (D.css && !document.querySelector(`link[href="${D.css}"]`)) {
    const l = document.createElement("link"); l.rel = "stylesheet"; l.href = D.css; document.head.appendChild(l);
  }

  let audio = null;
  function tone(kind) {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      const seq = kind === "chime" ? [[660, 0], [880, 0.18]] : kind === "critical" ? [[880, 0], [660, 0.22], [880, 0.44], [660, 0.66]] : [[740, 0], [740, 0.3]];
      seq.forEach(([f, d]) => {
        const o = audio.createOscillator(), g = audio.createGain();
        o.type = kind === "chime" ? "sine" : "square"; o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, audio.currentTime + d); g.gain.exponentialRampToValueAtTime(kind === "chime" ? 0.15 : 0.12, audio.currentTime + d + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + d + 0.2);
        o.connect(g).connect(audio.destination); o.start(audio.currentTime + d); o.stop(audio.currentTime + d + 0.22);
      });
    } catch (e) { /* no sound */ }
  }

  function box() {
    let b = document.getElementById("ioPop");
    if (!b) { b = document.createElement("div"); b.id = "ioPop"; document.body.appendChild(b); }
    return b;
  }

  async function camsInto(el, inc, big) {
    const C = await cctv();
    const cams = (inc.cameras || []).slice(0, 4);
    el.classList.add("n" + cams.length);
    if (!cams.length) {
      el.innerHTML = (inc.pictures || []).slice(0, 4).map((p) => `<img src="${p.url}" alt="">`).join("");
      return [];
    }
    const tiles = [];
    for (const c of cams) {
      const slot = document.createElement("div"); el.appendChild(slot);
      if (!C) { slot.innerHTML = `<div class="p-3 small text-secondary">${esc(c.name)}</div>`; continue; }
      try {
        const r = await C.get(`cameras/${c.id}`);
        const t = C.tile(r.camera, { sub: !big, actions: ["full", "siren", "light", "talk"], fill: true, big });
        slot.replaceWith(t); tiles.push(t);
      } catch (e) { slot.innerHTML = `<div class="p-3 small">${esc(c.name)}: ${esc(e.message || "no picture")}</div>`; }
    }
    return tiles;
  }

  function stopTiles(tiles) { (tiles || []).forEach((t) => t.player && t.player.stop()); }

  async function card(inc, meInfo) {
    const b = box();
    while (b.children.length >= 3) { const old = b.firstElementChild; stopTiles(old.tiles); old.remove(); }
    const c = document.createElement("div");
    c.className = "io-pop " + inc.level;
    c.innerHTML = `<div class="hd"><i class="bi ${inc.level === "critical" ? "bi-exclamation-octagon-fill" : "bi-bell-fill"}"></i><span>${esc(inc.title)}</span>
        <small>${new Date(inc.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</small></div>
      <div class="cams"></div>
      ${inc.detail || inc.area ? `<div class="bd">${esc(inc.detail)}${inc.area ? ` · <i class="bi bi-geo-alt"></i> ${esc(inc.area)}` : ""}</div>` : ""}
      <div class="ft">${meInfo.can_act ? `<button class="btn btn-sm btn-danger" data-x="ack"><i class="bi bi-check2"></i> Seen</button>` : ""}
        <a class="btn btn-sm btn-light" href="/iot/incidents/?id=${inc.id}"><i class="bi bi-box-arrow-up-right"></i> Open</a>
        ${inc.cameras.length && D.cctv ? `<a class="btn btn-sm btn-outline-light" href="/cctv/playback/?cameras=${inc.cameras.map((x) => x.id).join(",")}&t=${new Date(inc.at).getTime() - 10000}"><i class="bi bi-skip-backward"></i> Play back</a>` : ""}
        <button class="btn btn-sm btn-outline-light ms-auto" data-x="close"><i class="bi bi-x-lg"></i></button></div>`;
    b.appendChild(c);
    c.tiles = await camsInto(c.querySelector(".cams"), inc, false);
    const close = () => { stopTiles(c.tiles); c.remove(); };
    c.querySelector("[data-x=close]").onclick = close;
    const ack = c.querySelector("[data-x=ack]");
    if (ack) ack.onclick = () => post(`incidents/${inc.id}`, { action: "ack" }).then(close).catch(close);
    setTimeout(() => c.isConnected && close(), 180000);
  }

  async function takeover(inc, meInfo) {
    let t = document.getElementById("ioTake");
    if (t) { stopTiles(t.tiles); t.remove(); }
    t = document.createElement("div"); t.id = "ioTake";
    const n = Math.min(4, Math.max(1, inc.cameras.length));
    t.innerHTML = `<div class="top"><span class="flash"></span><h2>${esc(inc.title)}</h2>
        <span class="ms-auto">${esc(inc.area || "")} · ${new Date(inc.at).toLocaleTimeString()}</span></div>
      <div class="cams" style="--n:${n > 1 ? 2 : 1}"></div>
      <div class="d-flex gap-2">${meInfo.can_act ? `<button class="btn btn-danger btn-lg" data-x="ack"><i class="bi bi-check2-circle"></i> Seen — I am on it</button>` : ""}
        <a class="btn btn-light btn-lg" href="/iot/incidents/?id=${inc.id}">Details</a>
        <button class="btn btn-outline-light btn-lg ms-auto" data-x="close">Close</button></div>`;
    document.body.appendChild(t);
    t.tiles = await camsInto(t.querySelector(".cams"), inc, true);
    const close = () => { stopTiles(t.tiles); t.remove(); };
    t.querySelector("[data-x=close]").onclick = close;
    const ack = t.querySelector("[data-x=ack]");
    if (ack) ack.onclick = () => post(`incidents/${inc.id}`, { action: "ack" }).then(close).catch(close);
  }

  function chime(c) {
    const el = document.createElement("div"); el.className = "io-chime";
    el.innerHTML = `<i class="bi bi-door-open"></i> ${esc(c.name)}${c.area ? " · " + esc(c.area) : ""}`;
    document.body.appendChild(el); setTimeout(() => el.remove(), 4000);
  }

  async function start() {
    let meInfo;
    try { meInfo = await get("me"); } catch (e) { return; }
    if (!meInfo.popup) return;
    let since = meInfo.now, clock = Date.now() / 1000;
    const onCctv = location.pathname.startsWith("/cctv/");
    const tick = async () => {
      if (document.hidden) return setTimeout(tick, 5000);
      try {
        const r = await get(`watch?since=${encodeURIComponent(since)}&chime_since=${clock}`);
        since = r.now; clock = r.clock;
        document.dispatchEvent(new CustomEvent("io-watch", { detail: r }));
        for (const inc of r.new) {
          if (inc.sound && meInfo.sound) tone(inc.level === "critical" ? "critical" : "warn");
          if (inc.takeover) takeover(inc, meInfo);
          else if (!(onCctv && inc.cameras.length)) card(inc, meInfo);   // CCTV pages show their own alarm card
        }
        for (const c of r.chimes) { if (meInfo.sound) tone("chime"); chime(c); }
      } catch (e) { /* offline for a moment */ }
      setTimeout(tick, 3000);
    };
    setTimeout(tick, 1200);
  }
  window.EHSense = { card, takeover, tone };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
